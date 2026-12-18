import base64
import json

import httpx2
import pytest

from triage_agent.clients.github import GitHubError
from triage_agent.clients.github_writer import GitHubOutcomeUnknown, GitHubWriter


def writer_answering(answer, seen):
    def respond(request):
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return GitHubWriter("write-token-example", "acme/taskpad", httpx2.MockTransport(respond))


def test_labels_are_sent_to_the_one_repository_the_writer_was_made_for():
    seen = []

    url = writer_answering(httpx2.Response(200, content=b"[]"), seen).add_labels(4, ["bug"])

    [request] = seen
    assert (request.method, str(request.url)) == (
        "POST",
        "https://api.github.com/repos/acme/taskpad/issues/4/labels",
    )
    assert json.loads(request.content) == {"labels": ["bug"]}
    assert request.headers["Authorization"] == "Bearer write-token-example"
    assert url == "https://github.com/acme/taskpad/issues/4"


@pytest.mark.parametrize("status", [301, 401, 403, 404, 422, 429])
def test_refusal_is_a_plain_error_and_is_not_retried(status):
    seen = []

    with pytest.raises(GitHubError, match=f"refused.*{status}") as caught:
        writer_answering(httpx2.Response(status), seen).add_labels(4, ["bug"])

    assert not isinstance(caught.value, GitHubOutcomeUnknown)
    assert len(seen) == 1


@pytest.mark.parametrize("answer", [httpx2.ReadTimeout("slow"), httpx2.Response(502)])
def test_unclear_outcome_says_so_and_is_not_retried(answer):
    seen = []

    with pytest.raises(GitHubOutcomeUnknown, match="may have made the change"):
        writer_answering(answer, seen).add_labels(4, ["bug"])
    assert len(seen) == 1


def test_write_is_logged_without_token_or_labels(caplog):
    caplog.set_level("INFO")

    writer_answering(httpx2.Response(200), []).add_labels(4, ["private-label"])

    assert "GitHub POST /repos/acme/taskpad/issues/4/labels status=200" in caplog.text
    assert "write-token-example" not in caplog.text
    assert "private-label" not in caplog.text


@pytest.mark.parametrize("repository", ["taskpad", "acme/../x", "acme/taskpad/issues"])
def test_bad_repository_name_is_refused(repository):
    with pytest.raises(ValueError, match="repository"):
        GitHubWriter("t", repository)


@pytest.mark.parametrize("body", [b"not json", b"{}", b"[]"])
def test_posted_reply_without_a_usable_link_still_counts_as_posted(body):
    # 201 means it was posted. Calling it a failure would invite someone to post it again.
    url = writer_answering(httpx2.Response(201, content=body), []).post_reply(4, "Thanks!")

    assert url == "https://github.com/acme/taskpad/issues/4"


def test_reply_text_is_not_logged(caplog):
    caplog.set_level("INFO")

    writer_answering(httpx2.Response(201, json={}), []).post_reply(4, "private reply")

    assert "GitHub POST /repos/acme/taskpad/issues/4/comments status=201" in caplog.text
    assert "private reply" not in caplog.text


PLAN = {
    "title": "Fix plan for #4: Due-by",
    "path": "docs/fix-plans/issue-4-run-7.md",
    "body": "Change < to <=. Caf\u00e9.",
    "description": "Adds a plan only.",
}
PR_URL = "https://github.com/acme/taskpad/pull/9"


def writer_for_pr(seen, **answers):
    """A fake GitHub for the five calls that open a pull request. Override any answer by name."""
    steps = {
        "repo": httpx2.Response(200, json={"default_branch": "main"}),
        "ref": httpx2.Response(200, json={"object": {"sha": "a" * 40}}),
        "branch": httpx2.Response(201, json={}),
        "file": httpx2.Response(201, json={}),
        "pull": httpx2.Response(201, json={"html_url": PR_URL}),
    } | answers

    def respond(request):
        name = list(steps)[len(seen)]
        seen.append(request)
        if isinstance(steps[name], Exception):
            raise steps[name]
        return steps[name]

    return GitHubWriter("write-token-example", "acme/taskpad", httpx2.MockTransport(respond))


def test_fix_plan_is_added_on_a_new_branch_and_opened_as_a_pull_request():
    seen = []

    url = writer_for_pr(seen).open_fix_plan_pr(branch="triage/fix-plan-12", **PLAN)

    assert url == PR_URL
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/repos/acme/taskpad"),
        ("GET", "/repos/acme/taskpad/git/ref/heads/main"),
        ("POST", "/repos/acme/taskpad/git/refs"),
        ("PUT", "/repos/acme/taskpad/contents/docs/fix-plans/issue-4-run-7.md"),
        ("POST", "/repos/acme/taskpad/pulls"),
    ]
    branch, file, pull = [json.loads(r.content) for r in seen[2:]]
    assert branch == {"ref": "refs/heads/triage/fix-plan-12", "sha": "a" * 40}
    assert base64.b64decode(file["content"]).decode() == PLAN["body"]
    assert (file["branch"], file["message"]) == ("triage/fix-plan-12", PLAN["title"])
    assert pull == {
        "title": PLAN["title"],
        "head": "triage/fix-plan-12",
        "base": "main",
        "body": PLAN["description"],
    }


@pytest.mark.parametrize(
    "path", ["src/app.py", "docs/fix-plans/../../a.md", "docs/fix-plans/x.py", ".github/x.md"]
)
def test_only_a_markdown_file_in_the_plans_folder_can_be_added(path):
    seen = []

    with pytest.raises(ValueError, match="fix plan path"):
        writer_for_pr(seen).open_fix_plan_pr(branch="b", **(PLAN | {"path": path}))
    assert seen == []


@pytest.mark.parametrize("step", ["repo", "ref"])
@pytest.mark.parametrize(
    "answer", [httpx2.ReadTimeout("slow"), httpx2.Response(502), httpx2.Response(200, json=[])]
)
def test_problem_before_the_first_change_says_nothing_changed(step, answer):
    with pytest.raises(GitHubError, match="nothing was changed") as caught:
        writer_for_pr([], **{step: answer}).open_fix_plan_pr(branch="b", **PLAN)
    assert not isinstance(caught.value, GitHubOutcomeUnknown)


@pytest.mark.parametrize("step", ["file", "pull"])
@pytest.mark.parametrize(
    ("answer", "kind"),
    [(httpx2.Response(422), GitHubError), (httpx2.ReadTimeout("slow"), GitHubOutcomeUnknown)],
)
def test_problem_halfway_names_the_branch_left_behind(step, answer, kind):
    seen = []

    with pytest.raises(kind, match="branch triage/fix-plan-12 was already created"):
        writer_for_pr(seen, **{step: answer}).open_fix_plan_pr(branch="triage/fix-plan-12", **PLAN)
    assert len(seen) == {"file": 4, "pull": 5}[step]


def test_opened_pull_request_without_a_link_still_counts():
    url = writer_for_pr([], pull=httpx2.Response(201, content=b"?")).open_fix_plan_pr(
        branch="b", **PLAN
    )

    assert url == "https://github.com/acme/taskpad/pulls"
