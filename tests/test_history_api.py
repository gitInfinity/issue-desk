from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert

from triage_agent.models import AuditEvent, Issue, ProposedAction, Repository, RunStep, TriageRun

pytestmark = pytest.mark.integration

START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def at(seconds):
    return START + timedelta(seconds=seconds)


@pytest.fixture
def run_id(db):
    """A run whose one action was approved and then failed. Rows are saved out of order."""

    def add(model, **values):
        return db.execute(insert(model).values(**values).returning(model.id)).scalar_one()

    repository_id = add(Repository, owner="acme", name="taskpad")
    issue_id = add(
        Issue,
        repository_id=repository_id,
        number=4,
        title="t",
        state="open",
        github_updated_at=START,
    )
    run_id = add(
        TriageRun,
        issue_id=issue_id,
        issue_title="t",
        status="completed",
        category="question",
        created_at=at(0),
    )
    other_run = add(TriageRun, issue_id=issue_id, issue_title="other", created_at=at(0))
    action_id = add(
        ProposedAction,
        run_id=run_id,
        action_type="post_reply",
        payload={"body": "Thanks!"},
        status="failed",
        decided_by="maintainer",
        decided_at=at(10),
        error="GitHub refused the request with status 403",
        created_at=at(4),
    )
    action = {"run_id": run_id, "action_id": action_id, "event_type": "action_status_changed"}
    run = {"run_id": run_id, "event_type": "run_status_changed", "actor": "system"}

    def event(seconds, old, new, **values):
        add(AuditEvent, old_status=old, new_status=new, created_at=at(seconds), **values)

    event(1, "queued", "running", **run)
    event(4, "running", "completed", **run)
    event(12, "executing", "failed", actor="system", **action)
    event(11, "approved", "executing", actor="maintainer", **action)
    event(10, "pending", "approved", actor="maintainer", details={"note": "looks right"}, **action)
    event(2, "queued", "running", **(run | {"run_id": other_run}))
    step = {"run_id": run_id, "input": {}, "duration_ms": 7}
    add(
        RunStep,
        sequence=2,
        kind="tool_call",
        name="read_file",
        error="no such file",
        created_at=at(3),
        **step,
    )
    add(RunStep, sequence=1, kind="llm_call", name="m:free", output={}, created_at=at(2), **step)
    return run_id


def test_history_tells_the_whole_story_in_order(client, run_id):
    history = client.get(f"/triage-runs/{run_id}/history").json()

    assert [(e["actor"], e["what"]) for e in history] == [
        ("system", "run created"),
        ("system", "run queued -> running"),
        ("agent", "step 1: llm_call m:free"),
        ("agent", "step 2: tool_call read_file"),
        ("agent", "post_reply drafted"),
        ("system", "run running -> completed"),
        ("maintainer", "post_reply pending -> approved"),
        ("maintainer", "post_reply approved -> executing"),
        ("system", "post_reply executing -> failed"),
    ]
    assert [e["at"] for e in history] == sorted(e["at"] for e in history)


def test_history_shows_notes_errors_and_the_exact_content_approved(client, run_id):
    history = {e["what"]: e for e in client.get(f"/triage-runs/{run_id}/history").json()}

    assert history["post_reply pending -> approved"]["details"] == {"note": "looks right"}
    assert history["post_reply drafted"]["details"] == {"body": "Thanks!"}
    assert history["step 2: tool_call read_file"]["error"] == "no such file"
    assert "status 403" in history["post_reply executing -> failed"]["error"]
    assert history["post_reply approved -> executing"]["error"] is None


def test_history_of_unknown_run_gives_404(client):
    response = client.get("/triage-runs/999999/history")

    assert (response.status_code, response.json()) == (404, {"detail": "Triage run not found."})
