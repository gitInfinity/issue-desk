"""What the app can do with repositories. Knows nothing about HTTP."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from triage_agent.models import Repository


def list_repositories(session: Session) -> Sequence[Repository]:
    return session.scalars(select(Repository).order_by(Repository.owner, Repository.name)).all()


def get_repository(session: Session, repository_id: int) -> Repository | None:
    return session.get(Repository, repository_id)
