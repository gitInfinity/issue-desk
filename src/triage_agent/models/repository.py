from datetime import datetime

from sqlalchemy import DateTime, Index, false, func
from sqlalchemy.orm import Mapped, mapped_column

from triage_agent.db.base import Base


class Repository(Base):
    """A GitHub repository we may triage."""

    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str]
    name: Mapped[str]
    # Whether approved actions may change this repository. Read-only unless someone says otherwise.
    actions_allowed: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# GitHub ignores case, so encode/httpx and Encode/HTTPX must not become two rows.
Index(
    "uq_repositories_owner_name",
    func.lower(Repository.owner),
    func.lower(Repository.name),
    unique=True,
)
