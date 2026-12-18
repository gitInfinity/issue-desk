"""The only code that changes anything on GitHub. Used after approval, never by the agent.

Each writer works on one repository, fixed when it is created.
"""

import base64
import logging
import re
import time
from typing import Any
from urllib.parse import quote

import httpx2

from triage_agent.clients.github import API_VERSION, SAFE_NAME, GitHubError

logger = logging.getLogger(__name__)

# A fix plan is one Markdown file in this folder. Nothing else can be added, so no code can be.
PLAN_PATH = re.compile(r"docs/fix-plans/[A-Za-z0-9_-]+\.md")


class GitHubOutcomeUnknown(GitHubError):
    """We sent the change but got no clear answer, so it may or may not have happened."""


class GitHubWriter:
    def __init__(self, token: str, repository: str, transport: httpx2.BaseTransport | None = None):
        parts = repository.split("/")
        if len(parts) != 2 or not all(SAFE_NAME.fullmatch(part) for part in parts):
            raise ValueError("repository must look like owner/name")
        self.repository = repository
        self._http = httpx2.Client(
            base_url="https://api.github.com",
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "Authorization": f"Bearer {token}",
            },
            timeout=10,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def add_labels(self, issue_number: int, labels: list[str]) -> str:
        """Add labels, keeping the existing ones. Returns a link to the issue."""
        self._post(f"/repos/{self.repository}/issues/{issue_number}/labels", {"labels": labels})
        return self._issue_url(issue_number)

    def post_reply(self, issue_number: int, body: str) -> str:
        """Post a comment. GitHub notifies people, so it can't be quietly undone. Returns a link."""
        path = f"/repos/{self.repository}/issues/{issue_number}/comments"
        response = self._post(path, {"body": body})
        try:
            return response.json()["html_url"]
        except (ValueError, KeyError, TypeError):
            # It was posted, only the link is missing. An error here would look like a failure.
            return self._issue_url(issue_number)

    def open_fix_plan_pr(self, branch: str, title: str, path: str, body: str, description: str):
        """Add one Markdown file on a new branch and open a pull request. Returns its link.

        Takes several calls, so it can stop halfway. Nothing is undone automatically: the error
        names the branch that was left behind.
        """
        if not PLAN_PATH.fullmatch(path):
            raise ValueError("fix plan path must be a .md file in docs/fix-plans")
        repo = f"/repos/{self.repository}"
        base = self._read(repo, "default_branch")
        sha = self._read(f"{repo}/git/ref/heads/{quote(base)}", "object", "sha")
        self._post(f"{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
        content = base64.b64encode(body.encode()).decode()
        try:
            self._send(
                "PUT",
                f"{repo}/contents/{path}",
                {"message": title, "content": content, "branch": branch},
            )
            response = self._post(
                f"{repo}/pulls",
                {"title": title, "head": branch, "base": base, "body": description},
            )
        except GitHubError as error:
            raise type(error)(f"{error}; branch {branch} was already created") from error
        try:
            return response.json()["html_url"]
        except (ValueError, KeyError, TypeError):
            return f"https://github.com/{self.repository}/pulls"

    def _read(self, path: str, *keys: str) -> Any:
        """One value from a GET, needed before a change. A failure here means nothing changed."""
        try:
            value = self._send("GET", path).json()
            for key in keys:
                value = value[key]
            return value
        except (GitHubError, ValueError, KeyError, TypeError) as error:
            reason = error if isinstance(error, GitHubError) else "GitHub's answer made no sense"
            raise GitHubError(f"nothing was changed: {reason}") from error

    def _issue_url(self, issue_number: int) -> str:
        return f"https://github.com/{self.repository}/issues/{issue_number}"

    def _post(self, path: str, body: dict) -> httpx2.Response:
        return self._send("POST", path, body)

    def _send(self, method: str, path: str, body: dict | None = None) -> httpx2.Response:
        """Send one request. Never retried: repeating a change could make it twice."""
        started = time.perf_counter()
        try:
            response = self._http.request(method, path, json=body)
        except httpx2.TransportError as error:  # Includes timeouts.
            logger.error("GitHub %s %s failed: %s", method, path, type(error).__name__)
            raise GitHubOutcomeUnknown(
                "no answer from GitHub, so it may have made the change"
            ) from error
        status = response.status_code
        logger.log(
            logging.INFO if response.is_success else logging.ERROR,
            "GitHub %s %s status=%s duration_ms=%.1f",
            method,
            path,
            status,
            (time.perf_counter() - started) * 1000,
        )
        if status >= 500:
            raise GitHubOutcomeUnknown(f"GitHub answered {status}, so it may have made the change")
        if not response.is_success:
            raise GitHubError(f"GitHub refused the request with status {status}")
        return response
