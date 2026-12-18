"""Keeps a local, read-only copy of a repository, so code can be searched without GitHub's limits.

We only read files in the copy. Nothing in it is ever run.
"""

import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# Letters, digits, '-', '_' and '.', not starting with '-' or '.', so a name can't become a
# git option or climb out of the checkout folder.
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
TIMEOUT_SECONDS = 120


class GitError(Exception):
    pass


@dataclass(frozen=True)
class Checkout:
    path: Path
    commit_sha: str  # Which version of the code we have, so a triage run can say what it saw.


def update_checkout(base_dir: Path, owner: str, name: str, url: str | None = None) -> Checkout:
    """Clone the repository the first time, then bring it up to date. Only the latest commit."""
    if not (SAFE_NAME.fullmatch(owner) and SAFE_NAME.fullmatch(name)):
        raise ValueError("not a valid repository name")
    url = url or f"https://github.com/{owner}/{name}.git"
    path = base_dir / owner / name
    if (path / ".git").exists():
        action = "update"
        run_git(["fetch", "--depth", "1", "origin", "HEAD"], cwd=path, failure="fetch failed")
        # Also throws away anything changed in the copy by mistake.
        run_git(["reset", "--hard", "FETCH_HEAD"], cwd=path, failure="reset failed")
    else:
        action = "clone"
        path.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        run_git(["clone", "--depth", "1", "--", url, str(path)], cwd=None, failure="clone failed")
        logger.debug("git clone took %.1fs", time.perf_counter() - started)
    commit_sha = run_git(["rev-parse", "HEAD"], cwd=path, failure="rev-parse failed")
    logger.info("git %s %s/%s done commit=%s", action, owner, name, commit_sha[:12])
    return Checkout(path=path, commit_sha=commit_sha)


def run_git(args: list[str], cwd: Path | None, failure: str) -> str:
    """Run git with a time limit. A list of arguments and no shell, so nothing is interpreted."""
    started = time.perf_counter()
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            # Never stop to ask for a password: a private repository should fail, not hang.
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired as error:
        logger.error("git %s timed out after %ss", args[0], TIMEOUT_SECONDS)
        raise GitError(f"{failure}: timed out") from error
    except OSError as error:
        logger.error("git could not be started: %s", type(error).__name__)
        raise GitError(f"{failure}: git could not be started") from error
    if result.returncode != 0:
        # The last line of git's message says what went wrong, without dumping everything.
        reason = (result.stderr.strip().splitlines() or ["no message"])[-1][:200]
        logger.warning("git %s failed (%.1fs): %r", args[0], time.perf_counter() - started, reason)
        raise GitError(f"{failure}: {reason}")
    return result.stdout.strip()
