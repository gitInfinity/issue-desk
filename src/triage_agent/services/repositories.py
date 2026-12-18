"""What the app can do with repositories. Knows nothing about HTTP."""

import logging
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from triage_agent.models import Repository

logger = logging.getLogger(__name__)


def list_repositories(session: Session) -> Sequence[Repository]:
    return session.scalars(select(Repository).order_by(Repository.owner, Repository.name)).all()


def get_repository(session: Session, repository_id: int) -> Repository | None:
    return session.get(Repository, repository_id)


def add_repository(session: Session, owner: str, name: str) -> Repository | None:
    """Save a new repository, read-only. Returns None if we already have it."""
    repository_id = session.scalar(
        # The database compares names ignoring case, and settles two requests at the same time.
        insert(Repository)
        .values(owner=owner, name=name)
        .on_conflict_do_nothing()
        .returning(Repository.id)
    )
    session.commit()
    if repository_id is None:
        return None
    logger.info("repository %s added: %s/%s", repository_id, owner, name)
    return session.get_one(Repository, repository_id)
