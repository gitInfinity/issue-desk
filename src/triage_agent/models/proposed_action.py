from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base

ACTION_TYPES = ("add_labels", "post_reply", "open_fix_plan_pr")
ACTION_STATUSES = ("pending", "approved", "rejected", "executing", "succeeded", "failed")


def one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ProposedAction(Base):
    """One change the agent drafted. Nothing happens on GitHub until a person approves it."""

    __tablename__ = "proposed_actions"
    __table_args__ = (
        UniqueConstraint("run_id", "action_type", name="uq_proposed_actions_run_id_action_type"),
        CheckConstraint(one_of("action_type", ACTION_TYPES), name="action_type"),
        CheckConstraint(one_of("status", ACTION_STATUSES), name="status"),
        # Decided means someone approved or rejected it: then we must know who and when.
        CheckConstraint(
            "(status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)",
            name="decided_has_who_and_when",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("triage_runs.id"))
    action_type: Mapped[str]
    # Exactly what would be sent to GitHub. Approval covers this content, so it never changes.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(server_default="pending")
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_url: Mapped[str | None]  # Link to the label change, comment or pull request.
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
