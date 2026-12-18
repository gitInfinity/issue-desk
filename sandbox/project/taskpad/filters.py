from datetime import date

from taskpad.store import Task


def due_by(tasks: list[Task], day: date) -> list[Task]:
    """Tasks due by the given day."""
    return [t for t in tasks if t.due is not None and t.due < day]


def open_only(tasks: list[Task]) -> list[Task]:
    return [t for t in tasks if not t.done]
