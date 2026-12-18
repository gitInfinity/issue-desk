"""Keeps tasks in one JSON file."""

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass
class Task:
    title: str
    due: date | None = None
    done: bool = False


def path() -> Path:
    return Path(os.environ.get("TASKPAD_FILE") or Path.home() / ".taskpad.json")


def load() -> list[Task]:
    if not path().exists():
        return []
    rows = json.loads(path().read_text(encoding="utf-8"))
    return [
        Task(r["title"], date.fromisoformat(r["due"]) if r["due"] else None, r["done"])
        for r in rows
    ]


def save(tasks: list[Task]) -> None:
    rows = [
        {"title": t.title, "due": t.due.isoformat() if t.due else None, "done": t.done}
        for t in tasks
    ]
    path().write_text(json.dumps(rows, indent=2), encoding="utf-8")
