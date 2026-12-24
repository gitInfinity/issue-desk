import json
import subprocess

import httpx2
import pytest

from triage_agent.agent.tools import MAX_OUTPUT_CHARS, ToolBox
from triage_agent.clients.github import GitHubClient

COMMITS = [
    {
        "sha": "a" * 40,
        "commit": {"message": "Fix filter", "author": {"date": "2026-12-01T10:00:00Z"}},
    }
]


@pytest.fixture
def toolbox(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "filters.py").write_text("def due_by(tasks, day):\n    return day < 3\n")
    (repo / "long.py").write_text(("due " + "x" * 300 + "\n") * 300)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    github = GitHubClient(
        token=None,
        transport=httpx2.MockTransport(lambda r: httpx2.Response(200, content=json.dumps(COMMITS))),
        sleep=lambda s: None,
    )
    return ToolBox(github=github, owner="acme", name="taskpad", checkout=repo)


def test_definitions_describe_every_tool_for_the_llm(toolbox):
    definitions = toolbox.definitions()

    names = [d["function"]["name"] for d in definitions]
    assert names == ["search_code", "read_file", "list_recent_commits", "get_commit"]
    search = definitions[0]["function"]
    assert search["description"]
    assert search["parameters"]["required"] == ["query"]
    assert all(d["type"] == "function" for d in definitions)


def test_search_code_tool_returns_json(toolbox):
    result = toolbox.run("search_code", '{"query": "def due_by"}')

    assert result.error is None
    assert json.loads(result.output) == [
        {"path": "filters.py", "line": 1, "text": "def due_by(tasks, day):"}
    ]


def test_github_tool_uses_the_repository_it_was_given(toolbox):
    result = toolbox.run("list_recent_commits", '{"limit": 1}')

    assert json.loads(result.output)[0]["message"] == "Fix filter"


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        ("delete_repository", "{}", "unknown tool"),
        ("search_code", "not json", "arguments are not valid JSON"),
        ("search_code", "{}", "query"),
        ("get_commit", '{"sha": "../x"}', "sha"),
        ("read_file", '{"path": "../../secret"}', "outside the code"),
    ],
)
def test_mistakes_come_back_as_errors_the_llm_can_read(toolbox, name, arguments, expected):
    result = toolbox.run(name, arguments)

    assert result.output == ""
    assert expected in result.error


def test_long_output_is_cut_and_marked(toolbox):
    result = toolbox.run("read_file", '{"path": "long.py", "start": 1, "end": 200}')

    assert result.output.endswith("...[cut: too long]")
    assert len(result.output) == MAX_OUTPUT_CHARS + len(" ...[cut: too long]")


def test_tool_calls_are_logged_without_arguments_or_output(toolbox, caplog):
    caplog.set_level("INFO")

    toolbox.run("search_code", '{"query": "very-private-text"}')

    assert "tool search_code ok" in caplog.text
    assert "very-private-text" not in caplog.text


@pytest.mark.parametrize(
    "problem",
    [subprocess.TimeoutExpired("git", 30), FileNotFoundError("git"), PermissionError("C:/secret")],
)
def test_search_that_breaks_is_reported_to_the_llm_not_raised(toolbox, monkeypatch, problem):
    def broken(*args, **kwargs):
        raise problem

    monkeypatch.setattr("triage_agent.services.code_search.subprocess.run", broken)

    assert toolbox.run("search_code", '{"query": "due"}').error == "code search is not working"


def test_unreadable_file_does_not_reveal_our_folders(toolbox, monkeypatch):
    def broken(*args, **kwargs):
        raise PermissionError("C:/Users/someone/private")

    monkeypatch.setattr("pathlib.Path.read_text", broken)

    result = toolbox.run("read_file", '{"path": "filters.py"}')

    assert result.error == "the file could not be read"


def test_a_search_without_matches_says_how_to_search(toolbox):
    result = toolbox.run("search_code", '{"query": "due.*day|nothing"}')

    assert result.error is None
    assert "plain text, not a pattern" in result.output


def test_an_option_the_tool_does_not_have_is_refused(toolbox):
    result = toolbox.run("search_code", '{"query": "due", "regex": true}')

    assert result.output == ""
    assert "regex: Extra inputs are not permitted" in result.error


def test_search_code_tool_can_search_one_file(toolbox):
    everywhere = json.loads(toolbox.run("search_code", '{"query": "due"}').output)
    result = toolbox.run("search_code", '{"query": "due", "path": "filters.py"}')

    assert {m["path"] for m in everywhere} == {"filters.py", "long.py"}
    assert result.error is None
    assert {m["path"] for m in json.loads(result.output)} == {"filters.py"}


def test_search_code_tool_refuses_a_path_outside_the_code(toolbox):
    result = toolbox.run("search_code", '{"query": "due", "path": "/acme/taskpad"}')

    assert result.output == ""
    assert "outside the code" in result.error
    assert "leave path empty to search everything" in result.error


@pytest.mark.parametrize("arguments", ['{"query": "due", "path": ""}', '{"query": "due"}'])
def test_search_code_tool_searches_everything_without_a_path(toolbox, arguments):
    result = toolbox.run("search_code", arguments)

    assert {m["path"] for m in json.loads(result.output)} == {"filters.py", "long.py"}


def test_search_code_path_is_offered_as_a_plain_string(toolbox):
    # A free model sent a null default as the text "None".
    path = toolbox.definitions()[0]["function"]["parameters"]["properties"]["path"]

    assert path["type"] == "string"
    assert path["default"] == ""
