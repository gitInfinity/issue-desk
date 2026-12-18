"""The only code that changes anything on GitHub. Used after approval, never by the agent.

Each writer works on one repository, fixed when it is created.
"""

import logging
import time

import httpx2

from triage_agent.clients.github import API_VERSION, SAFE_NAME, GitHubError

logger = logging.getLogger(__name__)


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

    def _issue_url(self, issue_number: int) -> str:
        return f"https://github.com/{self.repository}/issues/{issue_number}"

    def _post(self, path: str, body: dict) -> httpx2.Response:
        """Send one change. Never retried: repeating a change could make it twice."""
        started = time.perf_counter()
        try:
            response = self._http.post(path, json=body)
        except httpx2.TransportError as error:  # Includes timeouts.
            logger.error("GitHub POST %s failed: %s", path, type(error).__name__)
            raise GitHubOutcomeUnknown(
                "no answer from GitHub; it may have made the change"
            ) from error
        status = response.status_code
        logger.log(
            logging.INFO if response.is_success else logging.ERROR,
            "GitHub POST %s status=%s duration_ms=%.1f",
            path,
            status,
            (time.perf_counter() - started) * 1000,
        )
        if status >= 500:
            raise GitHubOutcomeUnknown(f"GitHub answered {status}; it may have made the change")
        if not response.is_success:
            raise GitHubError(f"GitHub refused the change with status {status}")
        return response
