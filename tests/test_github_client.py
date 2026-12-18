import json
import logging

import httpx2
import pytest

from triage_agent.clients.github import (
    GitHubClient,
    GitHubError,
    GitHubRateLimited,
    IssueNotFound,
)

ISSUE = {
    "number": 42,
    "title": "Timeout is ignored",
    "body": None,
    "state": "open",
    "updated_at": "2026-12-01T10:00:00Z",
    "user": {"login": "someone"},  # GitHub sends many more fields; we keep only ours.
}


def no_wait(seconds):
    """Stands in for time.sleep, so retry tests don't really wait."""


def client_answering(status=200, body=ISSUE, headers=None, seen=None, token=None):
    """A GitHubClient that never touches the network: every request gets this answer."""

    def answer(request):
        if seen is not None:
            seen.append(request)
        return httpx2.Response(status, content=json.dumps(body), headers=headers or {})

    return GitHubClient(token=token, transport=httpx2.MockTransport(answer), sleep=no_wait)


def client_giving_in_turn(*answers, waits):
    """GitHub's answers in order: a status code, or an exception to raise. Records each wait."""
    remaining = list(answers)

    def answer(request):
        next_answer = remaining.pop(0)
        if isinstance(next_answer, Exception):
            raise next_answer
        body = ISSUE if next_answer == 200 else {"message": "error"}
        return httpx2.Response(next_answer, content=json.dumps(body))

    client = GitHubClient(token=None, transport=httpx2.MockTransport(answer), sleep=waits.append)
    return client, remaining


def test_issue_is_fetched_and_parsed():
    seen = []

    issue = client_answering(seen=seen).get_issue("encode", "httpx", 42)

    assert (issue.number, issue.title, issue.body, issue.state) == (
        42,
        "Timeout is ignored",
        None,
        "open",
    )
    assert issue.updated_at.tzinfo is not None
    [request] = seen
    assert request.url == "https://api.github.com/repos/encode/httpx/issues/42"
    assert request.headers["X-GitHub-Api-Version"] == "2026-03-10"
    assert "Authorization" not in request.headers


def test_token_is_sent_when_given():
    seen = []

    client_answering(seen=seen, token="ghp_example").get_issue("encode", "httpx", 42)

    assert seen[0].headers["Authorization"] == "Bearer ghp_example"


def test_missing_issue_raises_issue_not_found():
    with pytest.raises(IssueNotFound):
        client_answering(404, {"message": "Not Found"}).get_issue("encode", "httpx", 42)


def test_pull_request_is_not_treated_as_an_issue():
    pull_request = ISSUE | {"pull_request": {"url": "https://api.github.com/..."}}

    with pytest.raises(IssueNotFound, match="pull request"):
        client_answering(body=pull_request).get_issue("encode", "httpx", 42)


@pytest.mark.parametrize(
    ("status", "headers", "expected_wait"),
    [
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1900000000"}, None),
        (429, {"retry-after": "30"}, 30),
    ],
)
def test_rate_limit_raises_rate_limited(status, headers, expected_wait):
    client = client_answering(status, {"message": "rate limit"}, headers)

    with pytest.raises(GitHubRateLimited) as caught:
        client.get_issue("encode", "httpx", 42)
    assert caught.value.retry_after == expected_wait


@pytest.mark.parametrize("status", [401, 403, 500, 502])
def test_other_failures_raise_github_error(status):
    with pytest.raises(GitHubError):
        client_answering(status, {"message": "nope"}).get_issue("encode", "httpx", 42)


def test_timeout_raises_github_error():
    def too_slow(request):
        raise httpx2.ReadTimeout("timed out", request=request)

    client = GitHubClient(token=None, transport=httpx2.MockTransport(too_slow), sleep=no_wait)

    with pytest.raises(GitHubError, match="did not answer"):
        client.get_issue("encode", "httpx", 42)


@pytest.mark.parametrize(
    ("owner", "name", "number"),
    [("encode", "../../user", 1), ("en code", "httpx", 1), ("encode", "httpx", 0)],
)
def test_suspicious_input_is_refused_without_calling_github(owner, name, number):
    seen = []

    with pytest.raises(ValueError):
        client_answering(seen=seen).get_issue(owner, name, number)
    assert seen == []


def test_log_line_has_the_call_but_no_token_or_issue_text(caplog):
    caplog.set_level(logging.INFO)
    client = client_answering(headers={"x-ratelimit-remaining": "57"}, token="ghp_example")

    client.get_issue("encode", "httpx", 42)

    [line] = [r.getMessage() for r in caplog.records if r.name == "triage_agent.clients.github"]
    assert "GET /repos/encode/httpx/issues/42 status=200" in line
    assert "rate_limit_remaining=57" in line
    assert "ghp_example" not in caplog.text
    assert "Timeout is ignored" not in caplog.text


def test_temporary_failures_are_retried_until_one_works():
    waits = []
    timeout = httpx2.ReadTimeout("timed out")
    client, remaining = client_giving_in_turn(502, timeout, 200, waits=waits)

    issue = client.get_issue("encode", "httpx", 42)

    assert issue.number == 42
    assert remaining == []
    assert len(waits) == 2
    assert 0.25 <= waits[0] <= 0.75  # About 0.5 seconds, varied at random.
    assert 0.5 <= waits[1] <= 1.5  # About twice as long.


def test_gives_up_after_three_attempts():
    waits = []
    client, remaining = client_giving_in_turn(503, 503, 503, 200, waits=waits)

    with pytest.raises(GitHubError, match="503"):
        client.get_issue("encode", "httpx", 42)

    assert remaining == [200]  # The fourth answer was never asked for.
    assert len(waits) == 2


def test_only_giving_up_is_logged_as_an_error(caplog):
    client, _ = client_giving_in_turn(httpx2.ReadTimeout("timed out"), 200, waits=[])
    client.get_issue("encode", "httpx", 42)
    assert not [r for r in caplog.records if r.levelname == "ERROR"]

    client, _ = client_giving_in_turn(503, 503, 503, waits=[])
    with pytest.raises(GitHubError):
        client.get_issue("encode", "httpx", 42)
    [error] = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert error == "GitHub GET /repos/encode/httpx/issues/42 gave up after 3 attempts"


@pytest.mark.parametrize("status", [401, 403, 404, 429])
def test_answers_that_wont_change_are_not_retried(status):
    waits = []
    client, remaining = client_giving_in_turn(status, 200, waits=waits)

    with pytest.raises(GitHubError):
        client.get_issue("encode", "httpx", 42)

    assert remaining == [200]
    assert waits == []


def test_each_retry_is_logged(caplog):
    client, _ = client_giving_in_turn(502, 200, waits=[])

    client.get_issue("encode", "httpx", 42)

    assert "GitHub GET /repos/encode/httpx/issues/42 attempt 1 of 3 failed" in caplog.text
    assert "retrying in" in caplog.text
