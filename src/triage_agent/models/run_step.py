from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base


class RunStep(Base):
    """One LLM call or one tool call inside a triage run, in the order they happened."""

    __tablename__ = "run_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uq_run_steps_run_id_sequence"),
        CheckConstraint("kind IN ('llm_call', 'tool_call')", name="kind"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The unique constraint starts with run_id, so it also serves as the index for this link.
    run_id: Mapped[int] = mapped_column(ForeignKey("triage_runs.id"))
    sequence: Mapped[int]
    kind: Mapped[str]
    name: Mapped[str]  # The model for an LLM call, the tool for a tool call.

    # JSON, because each kind of step has a different shape.
    input: Mapped[dict[str, Any]] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None]

    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
