import json

import httpx2
import pytest

from triage_agent.clients.github import MAX_FILES, MAX_PATCH_CHARS, GitHubClient, NotFoundOnGitHub

SHA = "a" * 40


def commit(sha=SHA, message="Fix timeout handling\n\nLonger explanation.", files=None):
    data = {
        "sha": sha,
        "commit": {
            "message": message,
            "author": {
                "name": "Someone",
                "email": "someone@example.com",
                "date": "2026-12-01T10:00:00Z",
            },
        },
    }
    if files is not None:
        data["files"] = files
    return data


def changed_file(name="httpx/_client.py", patch="@@ -1 +1 @@\n-old\n+new"):
    data = {"filename": name, "status": "modified", "additions": 1, "deletions": 1}
    if patch is not None:
        data["patch"] = patch
    return data


def client_answering(body, status=200, seen=None):
    def answer(request):
        if seen is not None:
            seen.append(request)
        return httpx2.Response(status, content=json.dumps(body))

    return GitHubClient(token=None, transport=httpx2.MockTransport(answer), sleep=lambda s: None)


def test_recent_commits_are_listed_without_author_details():
    seen = []
    client = client_answering([commit(), commit(sha="b" * 40, message="Add docs")], seen=seen)

    commits = client.list_recent_commits("encode", "httpx", limit=2)

    assert [c.sha for c in commits] == [SHA, "b" * 40]
    assert commits[0].message == "Fix timeout handling\n\nLonger explanation."
    assert commits[0].date.tzinfo is not None
    assert "someone@example.com" not in str(commits) and "Someone" not in str(commits)
    assert seen[0].url.path == "/repos/encode/httpx/commits"
    assert seen[0].url.params["per_page"] == "2"


@pytest.mark.parametrize("limit", [0, 101])
def test_commit_limit_must_be_between_1_and_100(limit):
    with pytest.raises(ValueError):
        client_answering([]).list_recent_commits("encode", "httpx", limit=limit)


def test_one_commit_comes_with_its_changed_files():
    client = client_answering(commit(files=[changed_file()]))

    found = client.get_commit("encode", "httpx", SHA)

    [file] = found.files
    assert (file.filename, file.status, file.additions, file.deletions) == (
        "httpx/_client.py",
        "modified",
        1,
        1,
    )
    assert file.patch == "@@ -1 +1 @@\n-old\n+new"
    assert not file.patch_truncated
    assert not found.files_truncated


def test_long_patches_and_many_files_are_cut_down_and_marked():
    files = [
        changed_file(f"file{n}.py", patch="+" * (MAX_PATCH_CHARS + 50))
        for n in range(MAX_FILES + 5)
    ]

    found = client_answering(commit(files=files)).get_commit("encode", "httpx", SHA)

    assert len(found.files) == MAX_FILES
    assert found.files_truncated
    assert len(found.files[0].patch) == MAX_PATCH_CHARS
    assert found.files[0].patch_truncated


def test_file_without_a_patch_is_kept():
    # GitHub leaves out the patch for binary files and very large changes.
    found = client_answering(commit(files=[changed_file(patch=None)])).get_commit(
        "encode", "httpx", SHA
    )

    assert found.files[0].patch is None
    assert not found.files[0].patch_truncated


@pytest.mark.parametrize("sha", ["not-a-sha", "abc", "a" * 41, "../issues"])
def test_suspicious_sha_is_refused_without_calling_github(sha):
    seen = []

    with pytest.raises(ValueError):
        client_answering(commit(), seen=seen).get_commit("encode", "httpx", sha)
    assert seen == []


def test_unknown_commit_raises_not_found():
    with pytest.raises(NotFoundOnGitHub):
        client_answering({"message": "Not Found"}, status=404).get_commit("encode", "httpx", SHA)


def test_unknown_repository_raises_not_found():
    with pytest.raises(NotFoundOnGitHub):
        client_answering({"message": "Not Found"}, status=404).list_recent_commits("encode", "nope")
