"""Search and read code in a local checkout. Read-only, and limited so results stay small."""

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

from triage_agent.clients.git import GitError

logger = logging.getLogger(__name__)

MAX_MATCHES = 30
MAX_MATCHES_PER_FILE = 5
MAX_LINE_CHARS = 200
MAX_LINES = 200
MAX_FILE_BYTES = 1_000_000


@dataclass(frozen=True)
class Match:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class FileExcerpt:
    path: str
    start: int
    end: int
    total_lines: int
    text: str  # Each line starts with its number, like "12: ...".


def search_code(checkout: Path, query: str) -> list[Match]:
    """Lines containing `query` as plain text, ignoring case, in files git tracks."""
    if not 1 <= len(query) <= 200:
        raise ValueError("query must be 1 to 200 characters")
    try:
        result = subprocess.run(
            # -F: plain text, not a pattern. -I: skip binary files. "-e" stops a query like
            # "--help" being read as an option.
            ["git", "grep", "-n", "-I", "-F", "-i", "--no-color", "-m", str(MAX_MATCHES_PER_FILE)]
            + ["-e", query],
            cwd=checkout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.error("git grep failed: %s", type(error).__name__)
        raise GitError("code search is not working") from error
    if result.returncode not in (0, 1):  # 1 means "no matches".
        logger.error("git grep failed: %r", result.stderr.strip()[:200])
        raise GitError("code search is not working")
    matches = []
    for line in result.stdout.splitlines()[:MAX_MATCHES]:
        path, number, text = line.split(":", 2)
        matches.append(Match(path=path, line=int(number), text=text.strip()[:MAX_LINE_CHARS]))
    logger.info("code search matches=%s", len(matches))  # The query itself may be untrusted.
    return matches


def read_file(checkout: Path, path: str, start: int = 1, end: int | None = None) -> FileExcerpt:
    """Lines `start` to `end` of one file, at most MAX_LINES of them."""
    root = checkout.resolve()
    target = (root / path).resolve()
    # resolve() follows "..", links and absolute paths, so this catches every way out.
    if not target.is_relative_to(root) or ".git" in target.relative_to(root).parts:
        raise ValueError("path is outside the code")
    if not target.is_file():
        raise ValueError("no such file")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("file is too large to read")
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        # Its own message would show the LLM where our folders are.
        logger.error("reading a file failed: %s", type(error).__name__)
        raise ValueError("the file could not be read") from error
    start = max(start, 1)
    end = min(end or len(lines), len(lines), start + MAX_LINES - 1)
    numbered = "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))
    relative = target.relative_to(root).as_posix()
    logger.info("read file %s lines %s-%s", relative, start, end)
    return FileExcerpt(path=relative, start=start, end=end, total_lines=len(lines), text=numbered)
