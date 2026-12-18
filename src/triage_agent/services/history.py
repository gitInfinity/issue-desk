"""One run's whole story, rebuilt from the database: steps, drafts, decisions and results."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from triage_agent.models import TriageRun
from triage_agent.services.actions import list_actions, list_audit_events
from triage_agent.services.triage import list_steps


@dataclass(frozen=True)
class HistoryEntry:
    at: datetime
    actor: str  # "system", "agent", or the name of the person who decided.
    what: str
    action_id: int | None = None
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def get_history(session: Session, run: TriageRun) -> list[HistoryEntry]:
    """Oldest first.

    Rows saved in one transaction share the same time. Python's sort keeps equal entries in the
    order we add them here: created, steps, drafts, then status changes.
    """
    actions = {action.id: action for action in list_actions(session, run_id=run.id)}
    entries = [HistoryEntry(run.created_at, "system", "run created")]
    for step in list_steps(session, run.id):
        what = f"step {step.sequence}: {step.kind} {step.name}"
        entries.append(HistoryEntry(step.created_at, "agent", what, error=step.error))
    for action in actions.values():
        entries.append(
            HistoryEntry(
                action.created_at,
                "agent",
                f"{action.action_type} drafted",
                action_id=action.id,
                details=action.payload,
            )
        )
    for event in list_audit_events(session, run.id):
        # The reason for a failure is stored on the run or action, not repeated in the event.
        subject = actions[event.action_id] if event.action_id else run
        name = subject.action_type if event.action_id else "run"
        entries.append(
            HistoryEntry(
                event.created_at,
                event.actor,
                f"{name} {event.old_status} -> {event.new_status}",
                action_id=event.action_id,
                error=subject.error if event.new_status == "failed" else None,
                details=event.details,
            )
        )
    return sorted(entries, key=lambda entry: entry.at)
