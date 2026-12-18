"""Build the taskpad project as its own Git repository: uv run python sandbox/build.py ../taskpad"""

import shutil
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).parent / "project"
BUG = "t.due < day"
CORRECT = "t.due <= day"


def build(target: Path) -> None:
    """Three commits. The second one introduces the bug, so recent changes lead to it."""
    if target.exists():
        raise SystemExit(f"{target} already exists; choose a new folder")
    shutil.copytree(PROJECT, target, ignore=shutil.ignore_patterns("__pycache__"))
    git(target, "init", "-q", "-b", "main")

    filters, storage = target / "taskpad" / "filters.py", target / "docs" / "storage.md"
    buggy, storage_text = filters.read_text(encoding="utf-8"), storage.read_text(encoding="utf-8")
    if buggy.count(BUG) != 1:
        raise SystemExit("filters.py does not contain the planned bug exactly once")

    write(filters, buggy.replace(BUG, CORRECT))
    storage.unlink()
    commit(target, "Add taskpad, a tiny to-do list for the terminal")
    write(filters, buggy)
    commit(target, "Simplify the due date comparison")
    storage.parent.mkdir(exist_ok=True)
    write(storage, storage_text)
    commit(target, "Document where tasks are stored")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def commit(target: Path, message: str) -> None:
    git(target, "add", ".")
    # A made-up author, so nobody's name or email ends up in the sandbox.
    author = ["-c", "user.name=taskpad", "-c", "user.email=taskpad@example.invalid"]
    git(target, *author, "commit", "-q", "-m", message)


def git(target: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "core.safecrlf=false", *args], cwd=target, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: uv run python sandbox/build.py <new folder>")
    build(Path(sys.argv[1]))
    print(f"built {sys.argv[1]}")
