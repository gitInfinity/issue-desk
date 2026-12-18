from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base


class AuditEvent(Base):
    """One status change: who did what, when. Insert-only: a database trigger refuses edits."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('run_status_changed', 'action_status_changed')", name="event_type"
        ),
        CheckConstraint(
            "(event_type = 'action_status_changed') = (action_id IS NOT NULL)",
            name="action_events_name_the_action",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("triage_runs.id"), index=True)
    action_id: Mapped[int | None] = mapped_column(ForeignKey("proposed_actions.id"), index=True)
    actor: Mapped[str]  # "system" for automatic changes, otherwise the approver's name.
    event_type: Mapped[str]
    old_status: Mapped[str]
    new_status: Mapped[str]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
