import json

import httpx2
import pytest
from sqlalchemy import insert, select

from triage_agent.api.dependencies import get_github
from triage_agent.clients.github import GitHubClient
from triage_agent.main import app
from triage_agent.models import Issue, Repository

pytestmark = pytest.mark.integration

ISSUE = {
    "number": 42,
    "title": "Timeout is ignored",
    "body": "Steps to reproduce...",
    "state": "open",
    "updated_at": "2026-12-01T10:00:00Z",
}


@pytest.fixture
def github(monkeypatch):
    """The real GitHub client, with GitHub's answers faked. Set .answer to change them."""

    class FakeGitHub:
        answer = httpx2.Response(200, content=json.dumps(ISSUE))
        calls = []

        def respond(self, request):
            self.calls.append(request.url.path)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    fake = FakeGitHub()
    # Looked up on every call, so a test can replace fake.respond.
    client = GitHubClient(
        token=None,
        transport=httpx2.MockTransport(lambda r: fake.respond(r)),
        sleep=lambda seconds: None,
    )
    monkeypatch.setitem(app.dependency_overrides, get_github, lambda: client)
    return fake


@pytest.fixture
def repository_id(db):
    statement = insert(Repository).values(owner="encode", name="httpx").returning(Repository.id)
    return db.execute(statement).scalar_one()


def test_issue_is_fetched_saved_and_returned(client, db, github, repository_id):
    response = client.post(f"/repositories/{repository_id}/issues/42/fetch")

    assert response.status_code == 200
    assert response.json()["title"] == "Timeout is ignored"
    assert github.calls == ["/repos/encode/httpx/issues/42"]
    assert db.execute(select(Issue.title)).scalar_one() == "Timeout is ignored"


def test_fetching_twice_keeps_one_row(client, db, github, repository_id):
    client.post(f"/repositories/{repository_id}/issues/42/fetch")
    client.post(f"/repositories/{repository_id}/issues/42/fetch")

    assert len(db.execute(select(Issue.id)).all()) == 1


def test_unknown_repository_gives_404_without_calling_github(client, github):
    response = client.post("/repositories/999999/issues/42/fetch")

    assert response.status_code == 404
    assert response.json() == {"detail": "Repository not found."}
    assert github.calls == []


def test_issue_missing_on_github_gives_404(client, github, repository_id):
    github.answer = httpx2.Response(404, content=b'{"message": "Not Found"}')

    response = client.post(f"/repositories/{repository_id}/issues/42/fetch")

    assert response.status_code == 404
    assert response.json() == {"detail": "encode/httpx#42 does not exist or is private"}


def test_rate_limit_gives_503_with_retry_after(client, github, repository_id):
    github.answer = httpx2.Response(429, headers={"retry-after": "30"}, content=b"{}")

    response = client.post(f"/repositories/{repository_id}/issues/42/fetch")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert response.json() == {"detail": "GitHub's rate limit was reached. Try again later."}


@pytest.mark.parametrize(
    "answer",
    [httpx2.Response(500, content=b"{}"), httpx2.ConnectError("refused")],
)
def test_github_failure_gives_502(client, db, github, repository_id, answer):
    github.answer = answer

    response = client.post(f"/repositories/{repository_id}/issues/42/fetch")

    assert response.status_code == 502
    assert response.json() == {"detail": "GitHub could not be reached or failed. Try again later."}
    assert db.execute(select(Issue.id)).all() == []


def test_issue_number_must_be_positive(client, github, repository_id):
    assert client.post(f"/repositories/{repository_id}/issues/0/fetch").status_code == 422
    assert github.calls == []


def test_no_database_transaction_is_open_while_waiting_for_github(db, github, repository_id):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from triage_agent.api.dependencies import get_session

    sessions = []

    def session_for_test():
        with Session(db, join_transaction_mode="create_savepoint") as session:
            sessions.append(session)
            yield session

    open_during_github_call = []
    real_answer = github.answer

    def answer_and_check(request):
        open_during_github_call.append(sessions[0].in_transaction())
        return real_answer

    github.respond = answer_and_check
    app.dependency_overrides[get_session] = session_for_test
    try:
        response = TestClient(app).post(f"/repositories/{repository_id}/issues/42/fetch")
    finally:
        del app.dependency_overrides[get_session]

    assert response.status_code == 200
    assert open_during_github_call == [False]
