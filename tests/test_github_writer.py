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
