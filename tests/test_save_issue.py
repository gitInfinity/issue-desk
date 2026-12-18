from datetime import UTC, datetime

import pytest
from sqlalchemy import func, insert, select

from triage_agent.clients.github import GitHubIssue
from triage_agent.models import Issue, Repository
from triage_agent.services.issues import save_issue

pytestmark = pytest.mark.integration

DEC_1 = datetime(2026, 12, 1, tzinfo=UTC)
DEC_2 = datetime(2026, 12, 2, tzinfo=UTC)


@pytest.fixture
def repository_id(db):
    statement = insert(Repository).values(owner="encode", name="httpx").returning(Repository.id)
    return db.execute(statement).scalar_one()


def from_github(title="It crashes", updated_at=DEC_1, **changes):
    values = {"number": 42, "title": title, "body": None, "state": "open", "updated_at": updated_at}
    return GitHubIssue(**(values | changes))


def count_issues(session):
    return session.scalar(select(func.count()).select_from(Issue))


def test_new_issue_is_inserted(session, repository_id):
    issue = save_issue(session, repository_id, from_github())

    assert (issue.number, issue.title, issue.github_updated_at) == (42, "It crashes", DEC_1)
    assert count_issues(session) == 1


def test_saving_again_updates_instead_of_duplicating(session, repository_id):
    # Kept on purpose: the session must not hand back this object with its old values.
    first = save_issue(session, repository_id, from_github())

    issue = save_issue(
        session, repository_id, from_github("It crashes on Windows", DEC_2, state="closed")
    )

    assert (issue.title, issue.state, issue.github_updated_at) == (
        "It crashes on Windows",
        "closed",
        DEC_2,
    )
    assert issue is first
    assert count_issues(session) == 1


def test_older_copy_never_overwrites_a_newer_one(session, repository_id):
    save_issue(session, repository_id, from_github("New title", DEC_2))

    issue = save_issue(session, repository_id, from_github("Old title", DEC_1))

    assert (issue.title, issue.github_updated_at) == ("New title", DEC_2)


def test_same_number_in_another_repository_is_a_different_issue(session, repository_id, db):
    other = db.execute(
        insert(Repository).values(owner="encode", name="starlette").returning(Repository.id)
    ).scalar_one()

    save_issue(session, repository_id, from_github())
    save_issue(session, other, from_github())

    assert count_issues(session) == 2


def test_save_is_logged_without_issue_text(session, repository_id, caplog):
    caplog.set_level("INFO")

    save_issue(session, repository_id, from_github("Secret-looking title"))

    assert f"saved issue repository_id={repository_id} number=42" in caplog.text
    assert "Secret-looking title" not in caplog.text
