"""What the app can do with issues. Knows nothing about HTTP."""

import logging
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from triage_agent.clients.github import GitHubClient, GitHubIssue
from triage_agent.models import Issue, Repository

logger = logging.getLogger(__name__)


def list_issues(
    session: Session, repository_id: int, state: str | None, limit: int
) -> Sequence[Issue]:
    """Newest first: higher numbers were opened later."""
    query = select(Issue).where(Issue.repository_id == repository_id)
    if state is not None:
        query = query.where(Issue.state == state)
    return session.scalars(query.order_by(Issue.number.desc()).limit(limit)).all()


def save_issue(session: Session, repository_id: int, fetched: GitHubIssue) -> Issue:
    """Insert the issue, or update our copy if we have it. Safe to call any number of times.

    Doesn't commit: the caller decides when the work is finished.
    """
    values = {
        "repository_id": repository_id,
        "number": fetched.number,
        "title": fetched.title,
        "body": fetched.body,
        "state": fetched.state,
        "github_updated_at": fetched.updated_at,
    }
    statement = insert(Issue).values(values)
    statement = statement.on_conflict_do_update(
        constraint="uq_issues_repository_id_number",
        set_={
            "title": statement.excluded.title,
            "body": statement.excluded.body,
            "state": statement.excluded.state,
            "github_updated_at": statement.excluded.github_updated_at,
            "fetched_at": func.now(),
        },
        # Two fetches can finish in either order. Never replace a newer copy with an older one.
        where=Issue.github_updated_at <= statement.excluded.github_updated_at,
    )
    session.execute(statement)
    issue = session.scalars(
        select(Issue)
        .where(Issue.repository_id == repository_id, Issue.number == fetched.number)
        .execution_options(populate_existing=True)  # Read the row again, not a cached copy.
    ).one()
    # Issue text is never logged: it's untrusted and can be long.
    logger.info(
        "saved issue repository_id=%s number=%s github_updated_at=%s",
        repository_id,
        issue.number,
        issue.github_updated_at.isoformat(),
    )
    return issue


def fetch_issue(
    session: Session, github: GitHubClient, repository: Repository, number: int
) -> Issue:
    """Fetch one issue from GitHub, save it, and commit."""
    owner, name, repository_id = repository.owner, repository.name, repository.id
    # End the read transaction so we don't hold a database connection while waiting for GitHub.
    session.rollback()
    fetched = github.get_issue(owner, name, number)
    issue = save_issue(session, repository_id, fetched)
    session.commit()
    return issue
