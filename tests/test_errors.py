import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from triage_agent.api.dependencies import get_engine, get_session
from triage_agent.db.engine import create_db_engine
from triage_agent.main import app

DATABASE_UNAVAILABLE = {"detail": "The database is unavailable. Try again shortly."}


def test_database_down_gives_503_and_logs_the_cause(monkeypatch, caplog):
    broken_engine = create_db_engine("postgresql+psycopg://triage:hunter2@127.0.0.1:1/triage")
    monkeypatch.setitem(app.dependency_overrides, get_engine, lambda: broken_engine)

    response = TestClient(app).get("/repositories")

    assert response.status_code == 503
    assert response.json() == DATABASE_UNAVAILABLE
    assert "database unavailable: 'connection failed" in caplog.text
    assert "hunter2" not in caplog.text


@pytest.mark.integration
def test_no_free_connection_gives_503(migrated_database, monkeypatch):
    engine = create_engine(app.state.engine.url, pool_size=1, max_overflow=0, pool_timeout=0.1)
    monkeypatch.setitem(app.dependency_overrides, get_engine, lambda: engine)

    with engine.connect():  # Holds the only connection.
        response = TestClient(app).get("/repositories")
    engine.dispose()

    assert response.status_code == 503
    assert response.json() == DATABASE_UNAVAILABLE


def test_unexpected_error_gives_json_without_details(monkeypatch):
    def broken_session():
        raise RuntimeError("private detail")

    monkeypatch.setitem(app.dependency_overrides, get_session, broken_session)

    response = TestClient(app, raise_server_exceptions=False).get("/repositories")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}


def test_missing_setting_is_named_in_the_logs(read_logs, app_state):
    app_state("llm", None)

    TestClient(app).post("/issues/1/triage-runs")

    assert any("refused: LLMNotConfigured" in line for line in read_logs())


def test_invalid_input_is_logged_without_its_value(read_logs):
    response = TestClient(app).get("/proposed-actions?status=hunter2")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "status"]
    [line] = [line for line in read_logs() if "invalid input" in line]
    assert "query.status" in line and "hunter2" not in line


@pytest.mark.integration
def test_database_errors_do_not_quote_the_values_we_sent(migrated_database):
    with pytest.raises(ProgrammingError) as caught, app.state.engine.connect() as connection:
        connection.execute(text("SELECT :value FROM no_such_table"), {"value": "hunter2"})

    assert "hunter2" not in str(caught.value)
