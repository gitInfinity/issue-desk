from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import insert, select, update

from triage_agent.agent.result import TriageResult
from triage_agent.models import Issue, Repository, TriageRun
from triage_agent.services.runs import (
    InvalidTransition,
    complete_run,
    create_run,
    fail_run,
    start_run,
)

pytestmark = pytest.mark.integration


def result(**changes):
    values = {
        "category": "bug",
        "confidence": 0.9,
        "reasoning": "The filter uses < instead of <=.",
        "labels": ["bug"],
        "reply": "Thanks, this looks like a bug.",
    }
    return TriageResult(**(values | changes))


@pytest.fixture
def issue(session, db):
    repository_id = db.execute(
        insert(Repository).values(owner="acme", name="taskpad").returning(Repository.id)
    ).scalar_one()
    issue_id = db.execute(
        insert(Issue)
        .values(
            repository_id=repository_id,
            number=1,
            title="Due-by filter is off by one",
            body="Tasks due that day are missing.",
            state="open",
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        .returning(Issue.id)
    ).scalar_one()
    return session.get(Issue, issue_id)


def test_new_run_is_queued_with_a_snapshot_of_the_issue(session, issue):
    run = create_run(session, issue)

    assert run.status == "queued"
    assert (run.issue_title, run.issue_body) == (issue.title, issue.body)


def test_run_goes_through_its_whole_life(session, issue):
    run = create_run(session, issue)

    start_run(session, run, commit_sha="abc123", model="z-ai/glm-5.3:free")
    assert (run.status, run.commit_sha) == ("running", "abc123")
    assert run.started_at is not None

    complete_run(session, run, result())
    assert (run.status, run.category, run.confidence) == ("completed", "bug", 0.9)
    assert run.finished_at is not None


def test_failure_keeps_a_shortened_reason(session, issue):
    run = create_run(session, issue)
    start_run(session, run, commit_sha="abc123", model="m")

    fail_run(session, run, "x" * 5_000)

    assert run.status == "failed"
    assert len(run.error) == 1_000


@pytest.mark.parametrize("first", ["complete", "start twice"])
def test_moves_that_skip_or_repeat_a_state_are_refused(session, issue, first):
    run = create_run(session, issue)

    with pytest.raises(InvalidTransition):
        if first == "complete":
            complete_run(session, run, result())  # queued -> completed skips running.
        else:
            start_run(session, run, commit_sha="a", model="m")
            start_run(session, run, commit_sha="a", model="m")


def test_finished_runs_cannot_change(session, issue):
    run = create_run(session, issue)
    start_run(session, run, commit_sha="a", model="m")
    fail_run(session, run, "broken")

    with pytest.raises(InvalidTransition, match="from failed to completed"):
        complete_run(session, run, result())


def test_only_one_of_two_racing_workers_can_start_a_run(session, issue, db):
    run = create_run(session, issue)
    # Another worker starts the run after we read it but before we try.
    db.execute(update(TriageRun).where(TriageRun.id == run.id).values(status="running"))

    with pytest.raises(InvalidTransition, match="no longer queued"):
        start_run(session, run, commit_sha="a", model="m")
    assert db.execute(select(TriageRun.commit_sha)).scalar_one() is None


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "duplicate"},  # Duplicate without the earlier issue's number.
        {"duplicate_of": 7},  # A number, but not a duplicate.
        {"confidence": 1.5},
        {"labels": ["bug"] * 6},
        {"category": "spam"},
    ],
)
def test_unacceptable_answers_are_rejected(changes):
    with pytest.raises(ValidationError):
        result(**changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"labels": ["browser"]},
        {"labels": ["bug", "feature"]},
        {"category": "duplicate", "duplicate_of": 3, "labels": ["bug"]},
    ],
)
def test_labels_other_than_the_category_and_needs_info_are_rejected(changes):
    with pytest.raises(ValidationError, match="labels may only be"):
        result(**changes)


def test_the_category_and_needs_info_are_accepted_as_labels():
    assert result(labels=["bug", "needs-info"]).labels == ["bug", "needs-info"]
    assert result(labels=[]).labels == []


def test_every_run_status_change_is_audited(session, issue, db):
    from triage_agent.models import AuditEvent

    run = create_run(session, issue)
    start_run(session, run, commit_sha="a", model="m")
    complete_run(session, run, result())

    events = db.execute(
        select(AuditEvent.actor, AuditEvent.old_status, AuditEvent.new_status).order_by(
            AuditEvent.id
        )
    ).all()
    assert events == [("system", "queued", "running"), ("system", "running", "completed")]
