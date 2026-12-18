from datetime import UTC, datetime

import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import DBAPIError

from triage_agent.models import AuditEvent, Issue, ProposedAction, Repository, TriageRun

pytestmark = pytest.mark.integration

KEY = "correct-horse-battery-staple"
AS_APPROVER = {"X-Approval-Key": KEY}


@pytest.fixture(autouse=True)
def approval_key(app_state):
    app_state("approval_key", SecretStr(KEY))
    app_state("approver_name", "maintainer")


@pytest.fixture
def action_id(db):
    repository_id = db.execute(
        insert(Repository).values(owner="a", name="b").returning(Repository.id)
    ).scalar_one()
    issue_id = db.execute(
        insert(Issue)
        .values(
            repository_id=repository_id,
            number=1,
            title="t",
            state="open",
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        .returning(Issue.id)
    ).scalar_one()
    run_id = db.execute(
        insert(TriageRun)
        .values(issue_id=issue_id, issue_title="t", status="completed", category="bug")
        .returning(TriageRun.id)
    ).scalar_one()
    return db.execute(
        insert(ProposedAction)
        .values(run_id=run_id, action_type="post_reply", payload={"body": "Thanks!"})
        .returning(ProposedAction.id)
    ).scalar_one()


def audit(db):
    return db.execute(
        select(AuditEvent.actor, AuditEvent.old_status, AuditEvent.new_status, AuditEvent.details)
    ).all()


def test_approve_records_who_and_when_with_an_audit_event(client, db, action_id):
    response = client.post(f"/proposed-actions/{action_id}/approve", headers=AS_APPROVER)

    assert response.status_code == 200
    action = response.json()
    assert (action["status"], action["decided_by"]) == ("approved", "maintainer")
    assert action["decided_at"] is not None
    assert audit(db) == [("maintainer", "pending", "approved", {})]


def test_reject_keeps_the_note(client, db, action_id):
    response = client.post(
        f"/proposed-actions/{action_id}/reject", headers=AS_APPROVER, json={"note": "Too blunt."}
    )

    assert response.json()["status"] == "rejected"
    assert audit(db) == [("maintainer", "pending", "rejected", {"note": "Too blunt."})]


@pytest.mark.parametrize("second", ["approve", "reject"])
def test_a_decided_action_cannot_be_decided_again(client, db, action_id, second):
    client.post(f"/proposed-actions/{action_id}/approve", headers=AS_APPROVER)

    response = client.post(f"/proposed-actions/{action_id}/{second}", headers=AS_APPROVER)

    assert response.status_code == 409
    assert "is approved" in response.json()["detail"]
    assert len(audit(db)) == 1


@pytest.mark.parametrize(
    "headers", [{}, {"X-Approval-Key": "wrong"}, {"X-Approval-Key": b"\xfc\xff"}]
)
def test_missing_or_wrong_key_is_refused_and_nothing_changes(
    client, db, action_id, headers, caplog
):
    response = client.post(f"/proposed-actions/{action_id}/approve", headers=headers)

    assert response.status_code == 401
    assert db.execute(select(ProposedAction.status)).scalar_one() == "pending"
    assert audit(db) == []
    assert "approval refused" in caplog.text
    assert KEY not in caplog.text


def test_without_a_configured_key_approvals_are_off(client, action_id, app_state):
    app_state("approval_key", None)

    response = client.post(f"/proposed-actions/{action_id}/approve", headers=AS_APPROVER)

    assert response.status_code == 503
    assert "APPROVAL_KEY" in response.json()["detail"]


def test_unknown_action_gives_404(client):
    response = client.post("/proposed-actions/999999/approve", headers=AS_APPROVER)

    assert response.status_code == 404


def test_audit_events_cannot_be_edited_or_deleted(client, db, action_id):
    client.post(f"/proposed-actions/{action_id}/approve", headers=AS_APPROVER)

    for statement in ["UPDATE audit_events SET actor = 'someone else'", "DELETE FROM audit_events"]:
        db.execute(text("SAVEPOINT attempt"))
        with pytest.raises(DBAPIError, match="audit_events rows are insert-only"):
            db.execute(text(statement))
        db.execute(text("ROLLBACK TO SAVEPOINT attempt"))
    assert audit(db)[0].actor == "maintainer"


def test_payload_is_frozen_but_status_can_change(db, action_id):
    db.execute(text("SAVEPOINT attempt"))
    with pytest.raises(DBAPIError, match="payload is frozen"):
        db.execute(update(ProposedAction).values(payload={"body": "Something else"}))
    db.execute(text("ROLLBACK TO SAVEPOINT attempt"))

    db.execute(
        update(ProposedAction).values(
            status="rejected", decided_by="m", decided_at=datetime.now(UTC)
        )
    )
    assert db.execute(select(ProposedAction.payload)).scalar_one() == {"body": "Thanks!"}
