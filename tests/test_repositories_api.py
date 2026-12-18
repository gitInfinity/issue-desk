import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from triage_agent.main import app
from triage_agent.models import Repository

pytestmark = pytest.mark.integration


def test_real_session_works_and_returns_its_connection(migrated_database):
    # The other tests replace get_session, so this one uses the real one.
    response = TestClient(app).get("/repositories")

    assert response.status_code == 200
    assert response.json() == []
    assert app.state.engine.pool.checkedout() == 0


def test_repositories_are_listed_by_owner_then_name(client, db):
    for owner, name in [("encode", "starlette"), ("encode", "httpx"), ("acme", "taskpad")]:
        db.execute(insert(Repository).values(owner=owner, name=name))

    repositories = client.get("/repositories").json()

    assert [f"{r['owner']}/{r['name']}" for r in repositories] == [
        "acme/taskpad",
        "encode/httpx",
        "encode/starlette",
    ]


def test_only_the_promised_fields_are_returned(client, db):
    db.execute(insert(Repository).values(owner="encode", name="httpx"))

    [repository] = client.get("/repositories").json()

    assert set(repository) == {"id", "owner", "name", "actions_allowed", "created_at"}
    assert repository["actions_allowed"] is False
