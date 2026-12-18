from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError

from triage_agent.models import Issue, Repository

pytestmark = pytest.mark.integration


def add_repository(db, name):
    statement = insert(Repository).values(owner="encode", name=name).returning(Repository.id)
    return db.execute(statement).scalar_one()


def add_issue(db, repository_id, **changes):
    values = {
        "repository_id": repository_id,
        "number": 1,
        "title": "It crashes",
        "state": "open",
        "github_updated_at": datetime(2026, 12, 1, tzinfo=UTC),
    }
    db.execute(insert(Issue).values(values | changes))


def test_issue_without_a_body_is_accepted(db):
    add_issue(db, add_repository(db, "httpx"))

    row = db.execute(select(Issue.body, Issue.fetched_at)).one()
    assert row.body is None
    assert row.fetched_at.tzinfo is not None


def test_two_repositories_can_use_the_same_issue_number(db):
    add_issue(db, add_repository(db, "httpx"), number=1)
    add_issue(db, add_repository(db, "starlette"), number=1)

    assert len(db.execute(select(Issue.id)).all()) == 2


def test_same_issue_twice_is_rejected(db):
    repository_id = add_repository(db, "httpx")
    add_issue(db, repository_id, number=1)

    with pytest.raises(IntegrityError, match="uq_issues_repository_id_number"):
        add_issue(db, repository_id, number=1)


def test_issue_for_unknown_repository_is_rejected(db):
    with pytest.raises(IntegrityError, match="fk_issues_repository_id_repositories"):
        add_issue(db, repository_id=999_999)


def test_repository_with_issues_cannot_be_deleted(db):
    repository_id = add_repository(db, "httpx")
    add_issue(db, repository_id)

    with pytest.raises(IntegrityError, match="fk_issues_repository_id_repositories"):
        db.execute(delete(Repository).where(Repository.id == repository_id))


def test_unknown_state_is_rejected(db):
    with pytest.raises(IntegrityError, match="ck_issues_state"):
        add_issue(db, add_repository(db, "httpx"), state="banana")
