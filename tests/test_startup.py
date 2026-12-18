import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.exc import OperationalError

import triage_agent.main as main
from triage_agent.models import Issue, Repository, TriageRun
from triage_agent.services.runs import fail_abandoned_runs


@pytest.mark.integration
def test_unfinished_runs_are_failed_and_finished_ones_are_left_alone(session, db):
    repository_id = db.execute(
        insert(Repository).values(owner="a", name="b").returning(Repository.id)
    ).scalar_one()
    statuses = [("queued", {}), ("running", {}), ("completed", {"category": "bug"})]
    for number, (status, extra) in enumerate(statuses, start=1):
        issue_id = db.execute(
            insert(Issue)
            .values(
                repository_id=repository_id,
                number=number,
                title="t",
                state="open",
                github_updated_at="2026-12-01T00:00:00Z",
            )
            .returning(Issue.id)
        ).scalar_one()
        db.execute(
            insert(TriageRun).values(issue_id=issue_id, issue_title="t", status=status, **extra)
        )

    assert fail_abandoned_runs(session) == 2

    rows = db.execute(select(TriageRun.status, TriageRun.error).order_by(TriageRun.id)).all()
    assert [r.status for r in rows] == ["failed", "failed", "completed"]
    assert rows[0].error.startswith("abandoned")


def test_server_start_cleans_up_and_stop_closes_connections(monkeypatch):
    events = []
    monkeypatch.setattr(main, "fail_abandoned_runs", lambda session: events.append("cleanup"))
    monkeypatch.setattr(main, "fail_interrupted_actions", lambda session: events.append("actions"))
    monkeypatch.setattr(main.app.state.github, "close", lambda: events.append("github closed"))

    with TestClient(main.app) as client:
        assert events == ["cleanup", "actions"]
        assert client.get("/health").status_code == 200

    assert events == ["cleanup", "actions", "github closed"]


def test_server_starts_even_if_the_database_is_down(monkeypatch, caplog):
    def database_down(session):
        raise OperationalError("SELECT", {}, Exception("connection refused"))

    monkeypatch.setattr(main, "fail_abandoned_runs", database_down)
    monkeypatch.setattr(main.app.state.github, "close", lambda: None)

    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
    assert "startup cleanup skipped" in caplog.text


def test_app_state_is_restored_after_tests_change_it(app_state):
    # Guards the app_state fixture itself: these values must survive other tests.
    assert main.app.state.approval_key is None
    assert main.app.state.llm is None
    assert main.app.state.approver_name == "maintainer"
