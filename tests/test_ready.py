import pytest
from fastapi.testclient import TestClient

from triage_agent.api.dependencies import get_engine
from triage_agent.db.engine import create_db_engine
from triage_agent.main import app


@pytest.mark.integration
def test_ready_when_postgres_is_up(migrated_database):
    response = TestClient(app).get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_not_ready_but_still_healthy_when_postgres_is_down(monkeypatch, caplog):
    nothing_listens_here = "postgresql+psycopg://triage:hunter2@127.0.0.1:1/triage"
    broken_engine = create_db_engine(nothing_listens_here)
    monkeypatch.setitem(app.dependency_overrides, get_engine, lambda: broken_engine)
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "database unavailable"}
    assert "database check failed" in caplog.text
    assert "hunter2" not in caplog.text
    assert client.get("/health").status_code == 200
