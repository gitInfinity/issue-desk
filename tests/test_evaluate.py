import json

import httpx2
import pytest

from triage_agent import evaluate
from triage_agent.clients.git import Checkout
from triage_agent.clients.github import GitHubClient, GitHubError, GitHubLabeledIssue
from triage_agent.clients.llm import LLMError, LLMRateLimited, LLMReply, ToolCall

CHECKOUT = Checkout(path=None, commit_sha="c" * 40)


def issue(number, *labels):
    return GitHubLabeledIssue(number=number, title=f"Title {number}", body="b", labels=labels)


def answer(category):
    arguments = {
        "category": category,
        "confidence": 0.9,
        "reasoning": "r",
        "labels": [],
        "reply": "r",
        "duplicate_of": 1 if category == "duplicate" else None,
    }
    return LLMReply(
        content=None, tool_calls=[ToolCall("c", "submit_triage", json.dumps(arguments))]
    )


class FakeLLM:
    model = "fake:free"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def complete(self, messages, tools):
        self.prompts.append(json.dumps(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


ISSUES = [issue(1, "bug"), issue(2, "question"), issue(3, "enhancement"), issue(4, "bug")]


def run(llm, path, picked=((2, "question"), (3, "feature"), (4, "bug")), max_llm_calls=8):
    evaluate.run(llm, None, CHECKOUT, ISSUES, list(picked), path, max_llm_calls)
    return evaluate.load_results(path, llm.model)


@pytest.mark.parametrize(
    ("labels", "category"),
    [
        (["bug", "http/2"], "bug"),
        (["enhancement"], "feature"),
        (["bug", "duplicate"], "duplicate"),
        (["bug", "question"], None),
        (["wontfix"], None),
        ([], None),
    ],
)
def test_category_comes_from_the_maintainers_labels(labels, category):
    assert evaluate.category_of(labels) == category


def test_newest_issues_are_picked_taking_turns():
    issues = [*ISSUES, issue(5, "bug"), issue(6)]

    assert evaluate.pick_issues(issues, per_category=2) == [
        (5, "bug"),
        (3, "feature"),
        (2, "question"),
        (4, "bug"),
    ]


def test_the_model_never_sees_the_labels(tmp_path):
    issues = [issue(1, "secret-label"), issue(2, "bug", "secret-label")]
    llm = FakeLLM(answer("bug"))

    evaluate.run(llm, None, CHECKOUT, issues, [(2, "bug")], tmp_path / "r", 8)

    assert "Title 1" in llm.prompts[0]
    assert "secret-label" not in llm.prompts[0]


def test_rate_limit_stops_and_the_next_run_continues(tmp_path):
    path = tmp_path / "results.jsonl"

    first = run(FakeLLM(answer("question"), LLMRateLimited("limit")), path)
    second = run(FakeLLM(answer("feature"), answer("question")), path)

    assert [r["number"] for r in first] == [2]
    assert [(r["number"], r["got"]) for r in second] == [
        (2, "question"),
        (3, "feature"),
        (4, "question"),
    ]


def test_outage_is_not_counted_but_giving_up_is(tmp_path):
    chat = LLMReply(content="hm")
    llm = FakeLLM(LLMError("down"), chat, chat, answer("bug"))

    results = run(llm, tmp_path / "results.jsonl", max_llm_calls=2)

    assert [(r["number"], r["got"]) for r in results] == [(3, None), (4, "bug")]
    assert "no acceptable answer" in results[0]["error"]


def test_repeated_outages_stop_the_eval(tmp_path):
    llm = FakeLLM(*[LLMError("down")] * 5)

    run(llm, tmp_path / "r", picked=[(n, "bug") for n in (1, 2, 3, 4)])

    assert len(llm.prompts) == evaluate.MAX_OUTAGES


def test_answers_of_another_model_are_not_mixed_in(tmp_path):
    run(FakeLLM(answer("question"), answer("bug"), answer("bug")), tmp_path / "r")

    assert evaluate.load_results(tmp_path / "r", "other:free") == []


def test_report_counts_per_category():
    rows = [
        {"expected": "bug", "got": "bug"},
        {"expected": "bug", "got": "question"},
        {"expected": "feature", "got": None},
        {"expected": "question", "got": "question"},
    ]

    text = evaluate.report(rows, total=40)

    assert "bug         1/2   question (1)" in text
    assert "feature     0/1   gave up (1)" in text
    assert "50% right on 4 of 40 issues (target 70%)" in text
    assert "Not finished" in text
    assert evaluate.report([], total=40) == "No answers yet."


def github_with(count):
    """Pages like the real GitHub: the next page's cursor comes in the Link header."""

    def respond(request):
        assert request.url.host == "api.github.com"
        assert "page" not in request.url.params  # GitHub refuses this after page 10.
        start = int(request.url.params.get("after", 0))
        rows = [
            {"number": n, "title": "t", "body": None, "labels": [{"name": "bug"}]}
            | ({"pull_request": {}} if n % 2 == 0 else {})
            for n in range(1, count + 1)[start : start + 100]
        ]
        more = f'<https://elsewhere.example/issues?after={start + 100}>; rel="next"'
        headers = {"Link": more} if start + 100 < count else {}
        return httpx2.Response(200, json=rows, headers=headers)

    return GitHubClient(token=None, transport=httpx2.MockTransport(respond))


@pytest.mark.parametrize("count", [0, 99, 100, 250])
def test_every_page_of_issues_is_read_without_pull_requests(count):
    issues = github_with(count).list_labeled_issues("encode", "httpx")

    assert [i.number for i in issues] == list(range(1, count + 1, 2))


def test_endless_pages_are_refused():
    with pytest.raises(GitHubError, match="more than"):
        github_with(10_100).list_labeled_issues("encode", "httpx")


def test_issues_are_downloaded_only_once(tmp_path):
    cache = tmp_path / "new" / "issues.json"

    first = evaluate.load_issues(github_with(5), cache)

    assert evaluate.load_issues(None, cache) == first
