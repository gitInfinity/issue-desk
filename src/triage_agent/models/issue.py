from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base


class Issue(Base):
    """Our latest copy of a GitHub issue. GitHub holds the original."""

    __tablename__ = "issues"
    __table_args__ = (
        UniqueConstraint("repository_id", "number", name="uq_issues_repository_id_number"),
        CheckConstraint("state IN ('open', 'closed')", name="state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id"))
    # The number people see on GitHub, like #42. Every repository starts again at 1.
    number: Mapped[int]
    title: Mapped[str]
    # GitHub sends null when the author wrote only a title.
    body: Mapped[str | None]
    state: Mapped[str]
    github_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
