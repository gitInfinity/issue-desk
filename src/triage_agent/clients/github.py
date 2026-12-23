"""Reads from GitHub's REST API. Read-only: this module has no way to change anything on GitHub."""

import logging
import random
import re
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal

import httpx2
from pydantic import BaseModel

logger = logging.getLogger(__name__)

API_VERSION = "2026-03-10"
# Owner and repository names: letters, digits, '-', '_' and '.'. Anything else could change the URL.
SAFE_NAME = re.compile(r"[A-Za-z0-9_.-]+")
COMMIT_SHA = re.compile(r"[0-9a-f]{7,40}")

# Limits on what we keep from one commit, so a huge change can't flood the agent.
MAX_ISSUE_PAGES = 100
MAX_FILES = 20
MAX_PATCH_CHARS = 4_000

# Retries are only for failures that may fix themselves. GET is safe to repeat: it changes nothing.
MAX_ATTEMPTS = 3
FIRST_WAIT = 0.5  # Seconds. Doubles after each failed attempt.
GITHUB_HAVING_TROUBLE = {500, 502, 503, 504}


class GitHubError(Exception):
    """GitHub couldn't give us an answer."""


class NotFoundOnGitHub(GitHubError):
    """It doesn't exist, or it's private and we can't see it."""


class RepositoryNotPublic(GitHubError):
    """Its text must not go to a free LLM, which may keep what we send."""


class IssueNotFound(NotFoundOnGitHub):
    pass


class GitHubUnavailable(GitHubError):
    """A timeout, a network problem or a 5xx answer. Trying again later may work."""


class GitHubRateLimited(GitHubError):
    def __init__(self, message: str, retry_after: int | None):
        super().__init__(message)
        self.retry_after = retry_after  # Seconds to wait, if GitHub said.


class GitHubIssue(BaseModel):
    """The fields we use. GitHub sends many more, which are ignored."""

    number: int
    title: str
    body: str | None
    state: Literal["open", "closed"]
    updated_at: datetime
    pull_request: dict | None = None  # Present only on pull requests.


class GitHubLabeledIssue(BaseModel):
    """Only for the eval: the agent itself is never shown labels."""

    number: int
    title: str
    body: str | None
    labels: list[str]


class GitHubCommitSummary(BaseModel):
    """Who made a commit is left out on purpose: the agent doesn't need names or email addresses."""

    sha: str
    date: datetime | None
    message: str


class GitHubFileChange(BaseModel):
    filename: str
    status: str
    additions: int
    deletions: int
    patch: str | None  # The diff. GitHub leaves it out for binary files and very large changes.
    patch_truncated: bool = False


class GitHubCommit(GitHubCommitSummary):
    files: list[GitHubFileChange]
    files_truncated: bool = False


def summarize(data: dict) -> dict:
    """The fields we keep from GitHub's commit data."""
    details = data["commit"]
    return {
        "sha": data["sha"],
        "date": (details.get("author") or {}).get("date"),
        "message": details["message"],
    }


def file_change(data: dict) -> GitHubFileChange:
    patch = data.get("patch")
    return GitHubFileChange(
        filename=data["filename"],
        status=data["status"],
        additions=data["additions"],
        deletions=data["deletions"],
        patch=patch[:MAX_PATCH_CHARS] if patch is not None else None,
        patch_truncated=patch is not None and len(patch) > MAX_PATCH_CHARS,
    )


@contextmanager
def reading_answer(what: str) -> Generator[None]:
    """Turn a malformed answer into a GitHubError. The original message could quote issue text."""
    try:
        yield
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        logger.error("could not read the answer about %s: %s", what, type(error).__name__)
        raise GitHubError("GitHub sent an answer we could not read") from error


def api_client(token: str | None, transport: httpx2.BaseTransport | None) -> httpx2.Client:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.Client(
        base_url="https://api.github.com",
        headers=headers,
        timeout=10,  # Seconds. Never wait forever.
        transport=transport,
    )


def check_repository(owner: str, name: str) -> None:
    if not (SAFE_NAME.fullmatch(owner) and SAFE_NAME.fullmatch(name)):
        raise ValueError("not a valid repository name")


class GitHubClient:
    def __init__(
        self,
        token: str | None,
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,  # Tests pass a stand-in that doesn't wait.
    ):
        self._sleep = sleep
        self._http = api_client(token, transport)

    def close(self) -> None:
        self._http.close()

    def require_public(self, owner: str, name: str) -> None:
        """Raise unless GitHub clearly says that everyone can see this repository."""
        check_repository(owner, name)
        response = self._get(f"/repos/{owner}/{name}")
        if response.status_code == 404:
            raise NotFoundOnGitHub(f"{owner}/{name} does not exist or is private")
        with reading_answer("a repository"):
            private = response.json()["private"]
        if private is not False:
            raise RepositoryNotPublic(f"{owner}/{name} is not public, so it can't be triaged")

    def get_issue(self, owner: str, name: str, number: int) -> GitHubIssue:
        check_repository(owner, name)
        if number < 1:
            raise ValueError("not a valid issue number")
        response = self._get(f"/repos/{owner}/{name}/issues/{number}")
        if response.status_code == 404:
            raise IssueNotFound(f"{owner}/{name}#{number} does not exist or is private")
        with reading_answer("an issue"):
            issue = GitHubIssue.model_validate_json(response.content)
        if issue.pull_request is not None:
            raise IssueNotFound(f"{owner}/{name}#{number} is a pull request")
        return issue

    def list_labeled_issues(self, owner: str, name: str) -> list[GitHubLabeledIssue]:
        """Every issue, open and closed, without pull requests. One request per 100 of them."""
        check_repository(owner, name)
        issues = []
        params = {"state": "all", "sort": "created", "direction": "asc", "per_page": 100}
        for _ in range(MAX_ISSUE_PAGES):
            response = self._get(f"/repos/{owner}/{name}/issues", params)
            if response.status_code == 404:
                raise NotFoundOnGitHub(f"{owner}/{name} does not exist or is private")
            with reading_answer("a list of issues"):
                issues += [
                    GitHubLabeledIssue(
                        number=row["number"],
                        title=row["title"],
                        body=row["body"],
                        labels=[label["name"] for label in row["labels"]],
                    )
                    for row in response.json()
                    if "pull_request" not in row
                ]
                # Page numbers stop working after page 10, so GitHub gives a cursor for the next
                # page. We take only the cursor: our token must not go to an address we were sent.
                next_page = httpx2.URL(response.links.get("next", {}).get("url", ""))
            if "after" not in next_page.params:
                return issues
            params["after"] = next_page.params["after"]
        raise GitHubError(f"{owner}/{name} has more than {MAX_ISSUE_PAGES * 100} issues")

    def list_recent_commits(
        self, owner: str, name: str, limit: int = 10
    ) -> list[GitHubCommitSummary]:
        """The newest commits on the default branch, newest first. Messages only, no diffs."""
        check_repository(owner, name)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        response = self._get(f"/repos/{owner}/{name}/commits", params={"per_page": limit})
        if response.status_code == 404:
            raise NotFoundOnGitHub(f"{owner}/{name} does not exist or is private")
        with reading_answer("recent commits"):
            return [GitHubCommitSummary(**summarize(item)) for item in response.json()]

    def get_commit(self, owner: str, name: str, sha: str) -> GitHubCommit:
        """One commit and the files it changed, cut down to MAX_FILES and MAX_PATCH_CHARS."""
        check_repository(owner, name)
        if not COMMIT_SHA.fullmatch(sha):
            raise ValueError("not a valid commit SHA")
        response = self._get(f"/repos/{owner}/{name}/commits/{sha}")
        if response.status_code == 404:
            raise NotFoundOnGitHub(f"commit {sha} not found in {owner}/{name}")
        with reading_answer("a commit"):
            data = response.json()
            files = data.get("files") or []
            return GitHubCommit(
                **summarize(data),
                files=[file_change(item) for item in files[:MAX_FILES]],
                files_truncated=len(files) > MAX_FILES,
            )

    def _get(self, path: str, params: dict | None = None) -> httpx2.Response:
        """Like _get_once, but tries again after temporary failures, waiting longer each time."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._get_once(path, params)
            except GitHubUnavailable as error:
                if attempt == MAX_ATTEMPTS:
                    logger.error("GitHub GET %s gave up after %s attempts", path, attempt)
                    raise
                # Random variation, so many clients that failed together don't retry together.
                wait = FIRST_WAIT * 2 ** (attempt - 1) * random.uniform(0.5, 1.5)
                logger.warning(
                    "GitHub GET %s attempt %s of %s failed (%s); retrying in %.1fs",
                    path,
                    attempt,
                    MAX_ATTEMPTS,
                    error,
                    wait,
                )
                self._sleep(wait)
        raise AssertionError("unreachable")

    def _get_once(self, path: str, params: dict | None = None) -> httpx2.Response:
        """Send one GET and log it. Returns 2xx and 404 responses; anything else raises."""
        started = time.perf_counter()
        try:
            response = self._http.get(path, params=params)
        except httpx2.TimeoutException as error:
            logger.warning("GitHub GET %s timed out", path)
            raise GitHubUnavailable("GitHub did not answer in time") from error
        except httpx2.TransportError as error:
            logger.warning("GitHub GET %s failed: %r", path, type(error).__name__)
            raise GitHubUnavailable("could not reach GitHub") from error

        status = response.status_code
        logger.log(
            logging.INFO if status < 400 or status == 404 else logging.WARNING,
            "GitHub GET %s status=%s duration_ms=%.1f rate_limit_remaining=%s",
            path,
            status,
            (time.perf_counter() - started) * 1000,
            response.headers.get("x-ratelimit-remaining", "?"),
        )
        if status < 400 or status == 404:
            return response
        retry_after = response.headers.get("retry-after")
        if status == 429 or retry_after or response.headers.get("x-ratelimit-remaining") == "0":
            wait = int(retry_after) if retry_after and retry_after.isdigit() else None
            raise GitHubRateLimited("GitHub rate limit reached", retry_after=wait)
        if status in GITHUB_HAVING_TROUBLE:
            raise GitHubUnavailable(f"GitHub answered {status}")
        raise GitHubError(f"GitHub answered {status}")
