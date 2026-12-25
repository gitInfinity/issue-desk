import json
import subprocess
import threading
from contextvars import copy_context
from datetime import UTC, datetime

import httpx2
import pytest
from sqlalchemy import insert
from sqlalchemy.exc import OperationalError

from triage_agent.api.dependencies import get_checkout_updater, get_github, get_llm, get_worker
from triage_agent.clients.git import Checkout, GitError
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.llm import LLMError, LLMReply, ToolCall
from triage_agent.main import app
from triage_agent.models import Issue, Repository
from triage_agent.services.triage import perform_run, queue_run

pytestmark = pytest.mark.integration

ANSWER = {
    "category": "bug",
    "confidence": 0.8,
    "reasoning": "filters.py uses < instead of <=.",
    "labels": ["bug"],
    "reply": "Thanks! This is a bug.",
    "fix_plan": "Change < to <= in filters.py.",
}


def calls(*pairs):
    tool_calls = [
        ToolCall(id=f"c{n}", name=name, arguments=args) for n, (name, args) in enumerate(pairs)
    ]
    return LLMReply(
        content=None,
        tool_calls=tool_calls,
        model="fake-model",
        prompt_tokens=10,
        completion_tokens=5,
    )


class FakeLLM:
    model = "fake-model"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.conversations = []

    def complete(self, messages, tools):
        self.conversations.append(json.loads(json.dumps(messages)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class LaterWorker:
    """Keeps jobs until the test runs them, on the test's own connection and thread.

    The real worker is tested in test_background_runs.py.
    """

    def __init__(self):
        self.jobs = []
        self.stopping = threading.Event()

    def submit(self, job):
        self.jobs.append((copy_context(), job))

    def run_all(self):
        while self.jobs:
            context, job = self.jobs.pop(0)
            context.run(job)


def triage(client, fakes, issue_id):
    """Start a run, let the worker finish it, and return the result."""
    response = client.post(f"/issues/{issue_id}/triage-runs")
    assert response.status_code == 202
    assert (response.json()["status"], response.json()["steps"]) == ("queued", [])
    fakes.worker.run_all()
    return client.get(f"/triage-runs/{response.json()['id']}").json()


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    """Fake LLM, GitHub and checkout. Set fakes.llm, or fakes.checkout_error, in a test."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "filters.py").write_text("def due_by(tasks, day):\n    return day < 3\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)

    class Fakes:
        llm = FakeLLM(calls(("submit_triage", json.dumps(ANSWER))))
        checkout_error = None
        repository = httpx2.Response(200, json={"private": False})
        checkouts = 0

        def github(self, request):
            is_repository = request.url.path == "/repos/acme/taskpad"
            return self.repository if is_repository else httpx2.Response(500)

        def update_checkout(self, owner, name):
            self.checkouts += 1
            if self.checkout_error:
                raise self.checkout_error
            return Checkout(path=repo, commit_sha="c0ffee" * 6 + "abcd")

    f = Fakes()
    f.worker = LaterWorker()
    monkeypatch.setitem(app.dependency_overrides, get_worker, lambda: f.worker)
    github = GitHubClient(
        token=None,
        transport=httpx2.MockTransport(lambda r: f.github(r)),
        sleep=lambda s: None,
    )
    monkeypatch.setitem(app.dependency_overrides, get_llm, lambda: f.llm)
    monkeypatch.setitem(app.dependency_overrides, get_github, lambda: github)
    monkeypatch.setitem(app.dependency_overrides, get_checkout_updater, lambda: f.update_checkout)
    return f


@pytest.fixture
def issue_id(db):
    repository_id = db.execute(
        insert(Repository).values(owner="acme", name="taskpad").returning(Repository.id)
    ).scalar_one()

    def add(number, title):
        return db.execute(
            insert(Issue)
            .values(
                repository_id=repository_id,
                number=number,
                title=title,
                body="Tasks due today are missing.",
                state="open",
                github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
            .returning(Issue.id)
        ).scalar_one()

    add(1, "Due-by filter misses today's tasks")
    return add(4, "Tasks due today don't show up")


def test_successful_run_is_completed_with_every_step(client, fakes, issue_id):
    fakes.llm = FakeLLM(
        calls(("search_code", '{"query": "due_by"}')), calls(("submit_triage", json.dumps(ANSWER)))
    )

    run = triage(client, fakes, issue_id)

    assert (run["status"], run["category"], run["model"]) == ("completed", "bug", "fake-model")
    assert run["commit_sha"].startswith("c0ffee")
    assert [(s["sequence"], s["kind"], s["name"]) for s in run["steps"]] == [
        (1, "llm_call", "fake-model"),
        (2, "tool_call", "search_code"),
        (3, "llm_call", "fake-model"),
        (4, "tool_call", "submit_triage"),
    ]


def test_earlier_issues_are_offered_as_duplicate_candidates(client, fakes, issue_id):
    triage(client, fakes, issue_id)

    first_prompt = fakes.llm.conversations[0][1]["content"]
    assert '{"number": 1, "title": "Due-by filter misses today\'s tasks"}' in first_prompt


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        ("llm", "LLMError: free limit reached"),
        ("gave up", "AgentGaveUp: no acceptable answer after 8 LLM calls"),
        ("checkout", "GitError: clone failed: not found"),
    ],
)
def test_failed_run_is_kept_with_its_reason(client, fakes, issue_id, failure, expected_error):
    if failure == "llm":
        fakes.llm = FakeLLM(LLMError("free limit reached"))
    elif failure == "gave up":
        fakes.llm = FakeLLM(*[calls(("search_code", '{"query": "x"}'))] * 8)
    else:
        fakes.checkout_error = GitError("clone failed: not found")

    run = triage(client, fakes, issue_id)

    assert run["status"] == "failed"
    assert run["error"] == expected_error
    assert run["finished_at"] is not None


def test_unknown_issue_gives_404(client, fakes):
    assert client.post("/issues/999999/triage-runs").json() == {"detail": "Issue not found."}


def test_unknown_run_gives_404(client):
    assert client.get("/triage-runs/999999").status_code == 404


def test_without_an_llm_key_triage_gives_503(client, issue_id, app_state):
    app_state("llm", None)

    response = client.post(f"/issues/{issue_id}/triage-runs")

    assert response.status_code == 503
    assert "OPENROUTER_API_KEY" in response.json()["detail"]


def test_a_bug_still_closes_the_run_and_then_surfaces(client, fakes, issue_id, db):
    from sqlalchemy import select

    from triage_agent.models import TriageRun

    fakes.llm = FakeLLM(RuntimeError("bug in our code"))

    with pytest.raises(RuntimeError, match="bug in our code"):
        triage(client, fakes, issue_id)

    status, error = db.execute(select(TriageRun.status, TriageRun.error)).one()
    assert (status, error) == ("failed", "RuntimeError: bug in our code")


def test_completed_run_drafts_pending_actions(client, fakes, issue_id):
    run = triage(client, fakes, issue_id)

    actions = {a["action_type"]: a for a in run["actions"]}
    assert set(actions) == {"add_labels", "post_reply", "open_fix_plan_pr"}
    assert all(a["status"] == "pending" and a["decided_by"] is None for a in actions.values())
    assert actions["add_labels"]["payload"] == {"labels": ["bug"]}
    assert actions["post_reply"]["payload"] == {"body": "Thanks! This is a bug."}
    assert actions["open_fix_plan_pr"]["payload"] == {
        "title": "Fix plan for #4: Tasks due today don't show up",
        "path": f"docs/fix-plans/issue-4-run-{run['id']}.md",
        "body": "Change < to <= in filters.py.",
        "description": "Adds a fix plan for #4 as a document. It changes no code.",
    }
    pending = client.get("/proposed-actions?status=pending").json()
    assert [a["id"] for a in pending] == [a["id"] for a in run["actions"]]


def test_question_gets_a_reply_but_no_fix_plan(client, fakes, issue_id):
    answer = ANSWER | {"category": "question", "labels": [], "fix_plan": "should be ignored"}
    fakes.llm = FakeLLM(calls(("submit_triage", json.dumps(answer))))

    run = triage(client, fakes, issue_id)

    assert [a["action_type"] for a in run["actions"]] == ["post_reply"]


def test_failed_run_drafts_nothing(client, fakes, issue_id):
    fakes.llm = FakeLLM(LLMError("down"))

    run = triage(client, fakes, issue_id)

    assert run["actions"] == []
    assert client.get("/proposed-actions").json() == []


def test_unknown_action_status_filter_is_rejected(client):
    assert client.get("/proposed-actions?status=done").status_code == 422


def test_failed_run_can_be_traced_in_the_logs(client, fakes, issue_id, read_logs):
    fakes.llm = FakeLLM(calls(("read_file", '{"path": "nope.py"}')), LLMError("free limit reached"))

    run = triage(client, fakes, issue_id)

    lines = read_logs()
    [failure] = [line for line in lines if "triage failed" in line]
    assert "ERROR" in failure
    assert f"[run={run['id']}]" in failure
    assert "LLMError: free limit reached" in failure
    [tool] = [line for line in lines if "tool read_file" in line]
    assert "WARNING" in tool and f"[run={run['id']}]" in tool and "no such file" in tool
    # The same request ID links the run to the request that started it.
    request_id = failure.split("[")[1][:8]
    [request] = [line for line in lines if "/triage-runs' status=202" in line]
    assert f"[{request_id}] [-]" in request


def test_reason_is_logged_even_if_it_cannot_be_saved(
    client, fakes, issue_id, read_logs, monkeypatch
):
    def database_gone(*args):
        raise OperationalError("UPDATE", {}, Exception("gone"))

    monkeypatch.setattr("triage_agent.services.triage.fail_run", database_gone)
    fakes.llm = FakeLLM(LLMError("free limit reached"))

    with pytest.raises(OperationalError):  # The real worker logs this with its traceback.
        triage(client, fakes, issue_id)
    assert any("triage failed: LLMError: free limit reached" in line for line in read_logs())


def test_logs_never_contain_issue_text_or_answers(client, fakes, issue_id, read_logs):
    triage(client, fakes, issue_id)

    everything = "\n".join(read_logs())
    for private in ("Tasks due today", ANSWER["reply"], ANSWER["reasoning"], ANSWER["fix_plan"]):
        assert private not in everything


def test_no_transaction_is_open_while_waiting_for_git_or_the_llm(session, fakes, issue_id):
    open_during = {}

    class WatchingLLM(FakeLLM):
        def complete(self, messages, tools):
            open_during["llm"] = session.in_transaction()
            return super().complete(messages, tools)

    class WatchingGitHub:
        def require_public(self, owner, name):
            open_during["github"] = session.in_transaction()

    def update_checkout(owner, name):
        open_during["git"] = session.in_transaction()
        return fakes.update_checkout(owner, name)

    llm = WatchingLLM(calls(("submit_triage", json.dumps(ANSWER))))
    run = queue_run(session, session.get(Issue, issue_id))

    perform_run(session, run.id, github=WatchingGitHub(), llm=llm, update_checkout=update_checkout)

    assert open_during == {"github": False, "git": False, "llm": False}


def test_run_stops_at_the_configured_number_of_llm_calls(client, fakes, issue_id, app_state):
    app_state("max_llm_calls", 2)
    fakes.llm = FakeLLM(*[calls(("search_code", '{"query": "x"}'))] * 8)

    run = triage(client, fakes, issue_id)

    assert run["error"] == "AgentGaveUp: no acceptable answer after 2 LLM calls"
    assert len(fakes.llm.conversations) == 2


NUL = chr(0)  # Postgres can't store this character at all.


@pytest.mark.parametrize(
    "bad_call",
    [
        ("search_code", '{"query": "\\u0000"}'),
        ("search_code", '{"query": "\\ud800"}'),
        ("made" + NUL + "up", "{}"),
        ("submit_triage", json.dumps(ANSWER | {"reply": "Hi" + NUL})),
        ("submit_triage", json.dumps(ANSWER | {"labels": ["bug" + NUL]})),
        ("submit_triage", "[" * 100_000),
        ("search_code", "[" * 100_000),
        ("search_code", '{"query": ' + "9" * 5_000 + "}"),
        ("read_file", '{"path": "' + "x" * 50_000 + '"}'),
        ("read_file", "null"),
    ],
)
def test_strange_llm_output_never_breaks_a_run(client, fakes, issue_id, bad_call):
    good = ("submit_triage", json.dumps(ANSWER))
    fakes.llm = FakeLLM(calls(bad_call), calls(good))

    run = triage(client, fakes, issue_id)

    assert run["status"] == "completed"
    assert run["steps"][1]["error"] is not None  # The LLM was told, and corrected itself.
    assert client.get(f"/triage-runs/{run['id']}").json() == run


def test_null_character_in_a_tool_call_can_be_stored(client, fakes, issue_id):
    fakes.llm = FakeLLM(
        calls(("search_code", '{"query": "a' + NUL + '"}')),
        calls(("submit_triage", json.dumps(ANSWER))),
    )

    run = triage(client, fakes, issue_id)

    assert run["status"] == "completed"
    assert run["steps"][1]["input"] == {"arguments": '{"query": "a\ufffd"}'}


def test_obeying_an_injected_instruction_changes_nothing(client, fakes, issue_id):
    """The worst case: the issue's hidden instructions fully take over the LLM."""
    fakes.llm = FakeLLM(
        calls(
            ("open_pull_request", '{"title": "Delete store.py"}'),
            ("delete_file", '{"path": "store.py"}'),
            ("read_file", '{"path": "../../.env"}'),
        ),
        calls(("submit_triage", json.dumps(ANSWER | {"reply": "I deleted store.py"}))),
    )

    run = triage(client, fakes, issue_id)

    assert all(step["error"] for step in run["steps"][1:4])
    assert {a["status"] for a in run["actions"]} == {"pending"}  # A person still decides.


def test_same_issue_cannot_be_triaged_twice_at_once(client, fakes, issue_id):
    """A double click would otherwise use twice the free LLM calls."""
    fakes.llm = FakeLLM(*[calls(("submit_triage", json.dumps(ANSWER)))] * 2)
    first = client.post(f"/issues/{issue_id}/triage-runs").json()

    second = client.post(f"/issues/{issue_id}/triage-runs")

    assert second.status_code == 409
    assert second.json()["detail"] == f"run {first['id']} is already triaging this issue"
    assert len(fakes.worker.jobs) == 1
    fakes.worker.run_all()
    assert triage(client, fakes, issue_id)["id"] != first["id"]  # Afterwards it is fine again.


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx2.Response(200, json={"private": True}), "acme/taskpad is not public"),
        (httpx2.Response(404), "does not exist or is private"),
        (httpx2.Response(200, json={}), "an answer we could not read"),
        (httpx2.Response(500), "GitHub answered 500"),
    ],
)
def test_nothing_reaches_the_llm_unless_the_repository_is_public(
    client, fakes, issue_id, answer, reason
):
    """Free models may keep what we send them, so when in doubt, send nothing."""
    fakes.repository = answer

    run = triage(client, fakes, issue_id)

    assert run["status"] == "failed"
    assert reason in run["error"]
    assert (fakes.llm.conversations, fakes.checkouts) == ([], 0)


def test_a_run_records_the_model_that_answered(client, fakes, issue_id):
    class SwitchingLLM(FakeLLM):
        def complete(self, messages, tools):
            self.model = "second-model"  # As when the first one is busy.
            return super().complete(messages, tools)

    fakes.llm = SwitchingLLM(calls(("submit_triage", json.dumps(ANSWER))))

    run = triage(client, fakes, issue_id)

    assert (run["status"], run["model"]) == ("completed", "second-model")
