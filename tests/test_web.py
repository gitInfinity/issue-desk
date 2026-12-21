"""The web interface, and the endpoints added for it."""

import re
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import insert

from triage_agent.api.pages import WEB
from triage_agent.main import app
from triage_agent.models import Issue, ProposedAction, Repository, TriageRun


def test_page_is_served_with_rules_that_block_foreign_scripts_and_framing():
    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    rules = response.headers["content-security-policy"].split("; ")
    assert {"default-src 'none'", "script-src 'self'", "frame-ancestors 'none'"} <= set(rules)
    assert "unsafe" not in response.headers["content-security-policy"]


def test_every_file_the_page_uses_is_served():
    client = TestClient(app)
    text = client.get("/").text + client.get("/static/app.css").text
    files = set(re.findall(r'/static/[^"]+', text))
    for script in WEB.glob("*.js"):
        imports = re.findall(r'from "\./([^"]+)"', script.read_text(encoding="utf-8"))
        files |= {f"/static/{name}" for name in imports}

    assert files >= {"/static/app.js", "/static/app.css", "/static/archivo.woff2"}
    assert "/static/run.js" in files
    answers = {file: client.get(file) for file in files}
    assert {file: a.status_code for file, a in answers.items()} == dict.fromkeys(files, 200)
    assert {a.headers["cache-control"] for a in answers.values()} == {"no-cache"}


def test_page_never_writes_html():
    """Drafts and issue text are untrusted, so the scripts may only add them as text."""
    scripts = list(WEB.glob("*.js"))
    script = "".join(path.read_text(encoding="utf-8") for path in scripts)

    writers = r"(?:inner|outer|set|insertAdjacent)HTML|document\.write|DOMParser|srcdoc|eval"
    assert len(scripts) > 1
    assert re.findall(writers, script) == []


def test_setup_says_what_is_switched_on_without_showing_keys(app_state):
    app_state("llm", None)
    app_state("approval_key", SecretStr("hunter2"))
    app_state("writer", SimpleNamespace(repository="acme/taskpad"))

    response = TestClient(app).get("/setup")

    assert response.json() == {
        "triage": False,
        "approve": True,
        "sandbox_repository": "acme/taskpad",
    }


def test_setup_when_nothing_is_switched_on():
    assert TestClient(app).get("/setup").json() == {
        "triage": False,
        "approve": False,
        "sandbox_repository": None,
    }


@pytest.fixture
def add_run(db):
    """Add a run of its own issue. Returns the run's ID."""
    repository_id = db.execute(
        insert(Repository)
        .values(owner="acme", name="taskpad", actions_allowed=True)
        .returning(Repository.id)
    ).scalar_one()
    numbers = iter(range(1, 100))

    def add(**changes):
        number = next(numbers)
        issue_id = db.execute(
            insert(Issue)
            .values(
                repository_id=repository_id,
                number=number,
                title="Edited since",
                state="open",
                github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
            .returning(Issue.id)
        ).scalar_one()
        defaults = {"issue_title": f"Title {number}", "issue_body": "Body", "status": "queued"}
        return db.execute(
            insert(TriageRun)
            .values(defaults | {"issue_id": issue_id} | changes)
            .returning(TriageRun.id)
        ).scalar_one()

    return add


def add_action(db, **changes):
    defaults = {"action_type": "post_reply", "payload": {"body": "Thanks!"}}
    return db.execute(
        insert(ProposedAction).values(defaults | changes).returning(ProposedAction.id)
    ).scalar_one()


@pytest.mark.integration
def test_runs_are_listed_newest_first_each_with_its_own_drafts(client, db, add_run):
    first = add_run(status="completed", category="bug", confidence=0.9)
    second = add_run(status="failed", error="LLMError: down")
    third = add_run(status="completed", category="question", confidence=0.4)
    reply_to_third = add_action(db, run_id=third)
    reply_to_first = add_action(db, run_id=first)
    labels = add_action(db, run_id=first, action_type="add_labels", payload={"labels": ["bug"]})

    runs = client.get("/triage-runs").json()

    assert [(run["id"], [a["id"] for a in run["actions"]]) for run in runs] == [
        (third, [reply_to_third]),
        (second, []),
        (first, [reply_to_first, labels]),
    ]
    assert runs[1]["error"] == "LLMError: down"
    assert (runs[2]["repository"], runs[2]["actions_allowed"]) == ("acme/taskpad", True)
    # The title the agent read, not the one the issue has now.
    assert (runs[2]["issue_number"], runs[2]["issue_title"]) == (1, "Title 1")


@pytest.mark.integration
def test_older_runs_come_in_pages(client, add_run):
    oldest, middle, newest = add_run(), add_run(), add_run()

    page = client.get("/triage-runs?limit=2").json()
    rest = client.get(f"/triage-runs?limit=2&before={page[-1]['id']}").json()

    assert [run["id"] for run in page] == [newest, middle]
    assert [run["id"] for run in rest] == [oldest]


@pytest.mark.integration
def test_runs_can_be_limited_to_one_repository(client, add_run):
    run_id = add_run()
    [run] = client.get("/triage-runs").json()
    repository_id = run["repository_id"]

    here = client.get(f"/triage-runs?repository_id={repository_id}").json()
    elsewhere = client.get(f"/triage-runs?repository_id={repository_id + 1}").json()

    assert [r["id"] for r in here] == [run_id]
    assert elsewhere == []


@pytest.mark.integration
def test_no_runs_gives_an_empty_list(client):
    assert client.get("/triage-runs").json() == []


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "before=0", "before=x"])
def test_bad_paging_is_rejected(query):
    assert TestClient(app).get(f"/triage-runs?{query}").status_code == 422


@pytest.mark.integration
def test_one_run_includes_the_issue_as_the_agent_read_it(client, add_run):
    run = client.get(f"/triage-runs/{add_run()}").json()

    assert (run["issue_title"], run["issue_body"]) == ("Title 1", "Body")
