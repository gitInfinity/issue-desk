"""The real worker thread, the real startup and shutdown, and rows that are really saved."""

import json
import threading
import time
from datetime import UTC, datetime

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text

from triage_agent.api.dependencies import get_checkout_updater, get_github
from triage_agent.clients.git import Checkout
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.llm import LLMClient, LLMReply, ToolCall
from triage_agent.core.logging_config import request_id
from triage_agent.main import app
from triage_agent.models import Issue, Repository, TriageRun
from triage_agent.services.worker import RunWorker

WAIT = 10  # Seconds. Only reached if something is broken.

ANSWER = {
    "category": "question",
    "confidence": 0.8,
    "reasoning": "r",
    "labels": [],
    "reply": "Thanks!",
}


def test_jobs_run_one_at_a_time_in_order():
    worker, events = RunWorker(), []
    first_started, release = threading.Event(), threading.Event()

    def first():
        events.append("first started")
        first_started.set()
        release.wait(WAIT)
        events.append("first done")

    worker.submit(first)
    worker.submit(lambda: events.append("second"))
    assert first_started.wait(WAIT)
    assert events == ["first started"]
    release.set()
    worker.stop()

    assert events == ["first started", "first done", "second"]


def test_crash_is_logged_with_its_request_id_and_the_next_job_still_runs(read_logs, caplog):
    worker, done = RunWorker(), threading.Event()

    def crash():
        raise RuntimeError("bug in our code")

    token = request_id.set("abcd1234")
    worker.submit(crash)
    request_id.reset(token)
    worker.submit(done.set)

    assert done.wait(WAIT)
    worker.stop()
    [line] = [line for line in read_logs() if "background job crashed" in line]
    assert "ERROR" in line and "[abcd1234]" in line
    assert "bug in our code" in caplog.text  # The traceback.


class WaitingLLM:
    """Doesn't answer until told to, so a test can look at a run that is in progress."""

    model = "fake:free"

    def __init__(self, tool, arguments):
        self.asked, self.release = threading.Event(), threading.Event()
        self.reply = LLMReply(content=None, tool_calls=[ToolCall("c", tool, arguments)])
        self.calls = 0

    def complete(self, messages, tools):
        self.calls += 1
        self.asked.set()
        assert self.release.wait(WAIT)
        return self.reply


@pytest.fixture
def issue_ids(migrated_database, monkeypatch, app_state, tmp_path):
    """Two issues, really saved, because the worker uses its own connection."""
    monkeypatch.setattr(app.state.github, "close", lambda: None)  # Other tests still need it.
    checkout = Checkout(path=tmp_path, commit_sha="c" * 40)
    monkeypatch.setitem(
        app.dependency_overrides, get_checkout_updater, lambda: lambda owner, name: checkout
    )
    public = httpx2.MockTransport(lambda r: httpx2.Response(200, json={"private": False}))
    github = GitHubClient(token=None, transport=public)
    monkeypatch.setitem(app.dependency_overrides, get_github, lambda: github)
    with app.state.engine.begin() as db:
        repository_id = db.execute(
            insert(Repository).values(owner="a", name="b").returning(Repository.id)
        ).scalar_one()
        ids = [
            db.execute(
                insert(Issue)
                .values(
                    repository_id=repository_id,
                    number=number,
                    title="t",
                    state="open",
                    github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
                )
                .returning(Issue.id)
            ).scalar_one()
            for number in (1, 2)
        ]
    yield ids
    with app.state.engine.begin() as db:
        db.execute(
            text(
                "TRUNCATE repositories, issues, triage_runs, run_steps, proposed_actions, "
                "audit_events RESTART IDENTITY CASCADE"
            )
        )


@pytest.mark.integration
def test_answer_comes_at_once_and_the_run_finishes_later(issue_ids, app_state):
    llm = WaitingLLM("submit_triage", json.dumps(ANSWER))
    app_state("llm", llm)
    with TestClient(app) as client:
        started = client.post(f"/issues/{issue_ids[0]}/triage-runs")
        assert llm.asked.wait(WAIT)
        run_url = f"/triage-runs/{started.json()['id']}"
        in_progress = client.get(run_url).json()
        again = client.post(f"/issues/{issue_ids[0]}/triage-runs")
        other = client.post(f"/issues/{issue_ids[1]}/triage-runs")
        waiting = client.get(f"/triage-runs/{other.json()['id']}").json()

        llm.release.set()
        finished = threading.Event()
        app.state.worker.submit(finished.set)  # Runs after both triage runs.
        assert finished.wait(WAIT)
        result = client.get(run_url).json()

    assert started.status_code == 202
    assert in_progress["status"] == "running"
    assert again.status_code == 409
    assert (other.status_code, waiting["status"]) == (202, "queued")
    assert (result["status"], result["category"]) == ("completed", "question")


@pytest.mark.integration
def test_stopping_the_app_closes_runs_before_the_next_llm_call(issue_ids, app_state):
    llm = WaitingLLM("read_file", '{"path": "x"}')
    app_state("llm", llm)
    with TestClient(app) as client:
        llm.release = app.state.worker.stopping  # The LLM answers once shutdown has begun.
        for issue_id in issue_ids:
            client.post(f"/issues/{issue_id}/triage-runs")
        assert llm.asked.wait(WAIT)

    with app.state.engine.connect() as db:
        rows = db.execute(select(TriageRun.status, TriageRun.error)).all()
    assert [tuple(row) for row in rows] == [("failed", "RunInterrupted: the app was stopped")] * 2
    assert llm.calls == 1


@pytest.mark.integration
def test_stopping_the_app_ends_a_pause_for_a_busy_model(issue_ids, app_state):
    asked = threading.Event()

    def busy(request):
        asked.set()
        return httpx2.Response(429, json={"error": {"code": 429, "message": "busy"}})

    http_client = httpx2.Client(transport=httpx2.MockTransport(busy))
    models = ["x:free", "y:free"]
    app_state(
        "llm",
        LLMClient("sk-or-example", models, http_client=http_client, seconds_between_calls=20),
    )
    with TestClient(app) as client:
        client.post(f"/issues/{issue_ids[0]}/triage-runs")
        assert asked.wait(WAIT)
        started = time.monotonic()

    assert time.monotonic() - started < 10  # The pause itself is 20 seconds.
    with app.state.engine.connect() as db:
        assert db.execute(select(TriageRun.error)).scalar_one() == (
            "LLMInterrupted: the app was stopped"
        )
