from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base


class TriageRun(Base):
    """One attempt to triage an issue. An issue can have many."""

    __tablename__ = "triage_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="status"),
        CheckConstraint(
            "category IN ('bug', 'feature', 'question', 'duplicate')",
            name="category",
        ),
        CheckConstraint(
            "status <> 'completed' OR category IS NOT NULL",
            name="completed_has_category",
        ),
        CheckConstraint("status <> 'failed' OR error IS NOT NULL", name="failed_has_error"),
        # Two unfinished runs for one issue would waste LLM calls on the same question.
        Index(
            "uq_triage_runs_unfinished_issue",
            "issue_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id"), index=True)
    status: Mapped[str] = mapped_column(server_default="queued")

    # What the agent saw. The issues row changes when GitHub does; these must not.
    issue_title: Mapped[str]
    issue_body: Mapped[str | None]
    # The version of the code it searched, and the LLM it used.
    commit_sha: Mapped[str | None]
    model: Mapped[str | None]

    # What it decided. Empty until the run completes.
    category: Mapped[str | None]
    confidence: Mapped[float | None]
    duplicate_of_number: Mapped[int | None]
    reasoning: Mapped[str | None]

    # Why it failed, if it did.
    error: Mapped[str | None]

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
