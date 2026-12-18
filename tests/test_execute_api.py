import json
from datetime import UTC, datetime

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, update

from triage_agent.api.dependencies import get_github
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.github_writer import GitHubWriter
from triage_agent.main import app
from triage_agent.models import AuditEvent, Issue, ProposedAction, Repository, TriageRun
from triage_agent.services.actions import fail_interrupted_actions

pytestmark = pytest.mark.integration

KEY = {"X-Approval-Key": "test-key"}


@pytest.fixture
def github(app_state, db):
    """The real writer with a fake GitHub behind it. Set .answer to change what GitHub says."""

    class FakeGitHub:
        answer = httpx2.Response(200, content=b"[]")

        def __init__(self):
            self.requests = []
            self.status_during_call = None

        def respond(self, request):
            self.requests.append(request)
            self.status_during_call = db.execute(select(ProposedAction.status)).scalar_one()
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    fake = FakeGitHub()
    transport = httpx2.MockTransport(lambda r: fake.respond(r))
    app_state("writer", GitHubWriter("write-token-example", "acme/taskpad", transport))
    app_state("approval_key", SecretStr("test-key"))
    return fake


@pytest.fixture(autouse=True)
def issue_now(monkeypatch):
    """What the issue looks like on GitHub when we are about to act. Change it in a test."""
    issue = {
        "number": 4,
        "title": "t",
        "body": None,
        "state": "open",
        "updated_at": "2026-12-01T00:00:00Z",
    }
    client = GitHubClient(
        token=None,
        transport=httpx2.MockTransport(
            lambda r: httpx2.Response(issue.get("status", 200), content=json.dumps(issue))
        ),
        sleep=lambda seconds: None,
    )
    monkeypatch.setitem(app.dependency_overrides, get_github, lambda: client)
    return issue


@pytest.fixture
def add_action(db):
    def add(**changes):
        values = {
            "name": "taskpad",
            "actions_allowed": True,
            "action_type": "add_labels",
            "payload": {"labels": ["bug"]},
            "status": "approved",
        } | changes
        repository_id = db.execute(
            insert(Repository)
            .values(owner="acme", name=values["name"], actions_allowed=values["actions_allowed"])
            .returning(Repository.id)
        ).scalar_one()
        issue_id = db.execute(
            insert(Issue)
            .values(
                repository_id=repository_id,
                number=4,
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
        decided = values["status"] != "pending"
        return db.execute(
            insert(ProposedAction)
            .values(
                run_id=run_id,
                action_type=values["action_type"],
                payload=values["payload"],
                status=values["status"],
                decided_by="maintainer" if decided else None,
                decided_at=datetime.now(UTC) if decided else None,
            )
            .returning(ProposedAction.id)
        ).scalar_one()

    return add


def status(db):
    return db.execute(select(ProposedAction.status)).scalar_one()


def moves(db):
    query = select(AuditEvent.old_status, AuditEvent.new_status).order_by(AuditEvent.id)
    return db.execute(query).all()


def test_approved_labels_are_added_and_every_move_is_audited(client, db, github, add_action):
    response = client.post(f"/proposed-actions/{add_action()}/execute", headers=KEY)

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["result_url"] == "https://github.com/acme/taskpad/issues/4"
    assert len(github.requests) == 1
    assert github.status_during_call == "executing"  # Saved before GitHub was called.
    assert moves(db) == [("approved", "executing"), ("executing", "succeeded")]


@pytest.mark.parametrize("now", ["pending", "rejected", "executing", "succeeded", "failed"])
def test_only_approved_actions_reach_github(client, db, github, add_action, now):
    response = client.post(f"/proposed-actions/{add_action(status=now)}/execute", headers=KEY)

    assert response.status_code == 409
    assert github.requests == []
    assert status(db) == now


@pytest.mark.parametrize("changes", [{"actions_allowed": False}, {"name": "other"}])
def test_other_repositories_are_never_changed(client, db, github, add_action, changes):
    response = client.post(f"/proposed-actions/{add_action(**changes)}/execute", headers=KEY)

    assert response.status_code == 403
    assert github.requests == []
    assert status(db) == "approved"


def test_approved_reply_is_posted_exactly_as_approved(client, db, github, add_action):
    comment_url = "https://github.com/acme/taskpad/issues/4#issuecomment-1"
    github.answer = httpx2.Response(201, json={"html_url": comment_url})
    reply = "Thanks!\n\nThis is a bug in `filters.py`."
    action_id = add_action(action_type="post_reply", payload={"body": reply})

    response = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert (response.json()["status"], response.json()["result_url"]) == ("succeeded", comment_url)
    [request] = github.requests
    assert request.url.path == "/repos/acme/taskpad/issues/4/comments"
    assert json.loads(request.content) == {"body": reply}


def test_reply_is_never_posted_twice(client, db, github, add_action):
    github.answer = httpx2.ReadTimeout("slow")  # GitHub may have posted it.
    action_id = add_action(action_type="post_reply", payload={"body": "Thanks!"})

    first = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)
    second = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert "may have made the change" in first.json()["error"]
    assert second.status_code == 409
    assert len(github.requests) == 1


def test_approved_fix_plan_becomes_a_pull_request(client, db, github, add_action):
    pr_url = "https://github.com/acme/taskpad/pull/9"
    # One answer with every field the five calls look for.
    github.answer = httpx2.Response(
        201, json={"default_branch": "main", "object": {"sha": "a" * 40}, "html_url": pr_url}
    )
    payload = {
        "title": "Fix plan for #4",
        "path": "docs/fix-plans/issue-4-run-1.md",
        "body": "Change < to <=.",
        "description": "Adds a plan only.",
    }
    action_id = add_action(action_type="open_fix_plan_pr", payload=payload)

    response = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert (response.json()["status"], response.json()["result_url"]) == ("succeeded", pr_url)
    assert json.loads(github.requests[2].content)["ref"] == (
        f"refs/heads/triage/fix-plan-{action_id}"
    )


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx2.Response(403), "refused"),
        (httpx2.ReadTimeout("slow"), "may have made the change"),
    ],
)
def test_github_failure_is_final_and_explained(client, db, github, add_action, answer, reason):
    github.answer = answer
    action_id = add_action()

    action = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY).json()

    assert action["status"] == "failed"
    assert reason in action["error"]
    assert client.post(f"/proposed-actions/{action_id}/execute", headers=KEY).status_code == 409
    assert len(github.requests) == 1


def test_a_bug_closes_the_action_and_surfaces(client, db, github, add_action):
    github.answer = RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        client.post(f"/proposed-actions/{add_action()}/execute", headers=KEY)
    assert status(db) == "failed"


def test_executing_needs_the_approval_key(client, github, add_action):
    assert client.post(f"/proposed-actions/{add_action()}/execute").status_code == 401
    assert github.requests == []


def test_without_a_sandbox_nothing_can_be_executed(client, db, github, add_action, app_state):
    app_state("writer", None)

    response = client.post(f"/proposed-actions/{add_action()}/execute", headers=KEY)

    assert response.status_code == 503
    assert "SANDBOX_REPOSITORY" in response.json()["detail"]
    assert status(db) == "approved"


def test_interrupted_action_is_failed_at_startup_not_retried(session, db, add_action):
    add_action(status="executing")

    assert fail_interrupted_actions(session) == 1

    assert status(db) == "failed"
    assert "check the issue on GitHub" in db.execute(select(ProposedAction.error)).scalar_one()
    db.execute(update(ProposedAction).values(error=None))
    assert fail_interrupted_actions(session) == 0


def test_failed_action_can_be_traced_in_the_logs(client, github, add_action, read_logs):
    github.answer = httpx2.ReadTimeout("slow")
    action_id = add_action()

    client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    [line] = [line for line in read_logs() if "carrying out" in line and "failed" in line]
    assert "ERROR" in line and f"[action={action_id}]" in line
    assert "GitHubOutcomeUnknown: no answer from GitHub" in line
    assert line.endswith("<- ReadTimeout")


def test_result_link_is_logged_before_it_is_saved(client, github, add_action, read_logs):
    """If the database stops right after GitHub made the change, the log still knows."""
    action_id = add_action()

    client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    lines = read_logs()
    done = next(n for n, line in enumerate(lines) if "done on GitHub: https://github.com" in line)
    saved = next(n for n, line in enumerate(lines) if "executing -> succeeded" in line)
    assert done < saved


def test_refusals_say_why_in_the_logs(client, github, add_action, read_logs):
    action_id = add_action(actions_allowed=False)

    client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert any("refused: ActionNotAllowed: changes to" in line for line in read_logs())


@pytest.mark.parametrize("change", [{"title": "Something else"}, {"body": "Edited since"}])
def test_nothing_is_done_if_the_issue_was_edited(client, db, github, add_action, issue_now, change):
    """The draft was written, and approved, for text that is no longer there."""
    issue_now.update(change)
    action_id = add_action()

    response = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert response.status_code == 409
    assert "was edited after" in response.json()["detail"]
    assert github.requests == []
    assert status(db) == "approved"


@pytest.mark.parametrize(("answer", "expected"), [(500, 502), (404, 404)])
def test_nothing_is_done_if_the_issue_cannot_be_checked(
    client, db, github, add_action, issue_now, answer, expected
):
    issue_now["status"] = answer
    action_id = add_action()

    response = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert response.status_code == expected
    assert github.requests == []
    assert status(db) == "approved"


def test_an_empty_body_is_the_same_as_no_body(client, github, add_action, issue_now):
    issue_now["body"] = ""
    action_id = add_action()

    response = client.post(f"/proposed-actions/{action_id}/execute", headers=KEY)

    assert response.json()["status"] == "succeeded"
