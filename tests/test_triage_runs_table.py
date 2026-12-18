from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from triage_agent.models import Issue, Repository, TriageRun

pytestmark = pytest.mark.integration


@pytest.fixture
def issue_id(db):
    repository_id = db.execute(
        insert(Repository).values(owner="encode", name="httpx").returning(Repository.id)
    ).scalar_one()
    return db.execute(
        insert(Issue)
        .values(
            repository_id=repository_id,
            number=1,
            title="It crashes",
            state="open",
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        .returning(Issue.id)
    ).scalar_one()


def add_run(db, issue_id, **changes):
    values = {"issue_id": issue_id, "issue_title": "It crashes"}
    db.execute(insert(TriageRun).values(values | changes))


def test_new_run_is_queued_and_undecided(db, issue_id):
    add_run(db, issue_id)

    run = db.execute(select(TriageRun.status, TriageRun.category, TriageRun.started_at)).one()
    assert run.status == "queued"
    assert run.category is None
    assert run.started_at is None


def test_an_issue_can_be_triaged_more_than_once(db, issue_id):
    add_run(db, issue_id, status="failed", error="LLM timed out")
    add_run(db, issue_id, status="completed", category="bug")

    assert len(db.execute(select(TriageRun.id)).all()) == 2


def test_editing_the_issue_does_not_change_the_snapshot(db, issue_id):
    add_run(db, issue_id)
    db.execute(update(Issue).values(title="It crashes on Windows"))

    assert db.execute(select(TriageRun.issue_title)).scalar_one() == "It crashes"


@pytest.mark.parametrize(
    ("values", "broken_rule"),
    [
        ({"status": "banana"}, "ck_triage_runs_status"),
        ({"category": "banana"}, "ck_triage_runs_category"),
        ({"status": "completed"}, "ck_triage_runs_completed_has_category"),
        ({"status": "failed"}, "ck_triage_runs_failed_has_error"),
    ],
)
def test_impossible_runs_are_rejected(db, issue_id, values, broken_rule):
    with pytest.raises(IntegrityError, match=broken_rule):
        add_run(db, issue_id, **values)


@pytest.mark.parametrize("status", ["queued", "running"])
def test_an_issue_has_at_most_one_unfinished_run(db, issue_id, status):
    add_run(db, issue_id, status="running")

    with pytest.raises(IntegrityError, match="uq_triage_runs_unfinished_issue"):
        add_run(db, issue_id, status=status)
