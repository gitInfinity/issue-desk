"""The practice project must contain the planned bug, and the evidence the agent should find."""

import json
import subprocess
import sys

import pytest

from triage_agent.agent.tools import ToolBox

ADD = ["add", "Send report", "--due", "2026-12-20"]


def taskpad_cli(checkout, tmp_path, *args):
    env = {"TASKPAD_FILE": str(tmp_path / "tasks.json"), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [sys.executable, "-m", "taskpad", *args]
    return subprocess.run(
        command, cwd=checkout, env=env, capture_output=True, text=True, check=True
    ).stdout


def test_issue_1_really_happens(taskpad, tmp_path):
    taskpad_cli(taskpad.path, tmp_path, *ADD)

    assert "Send report" in taskpad_cli(taskpad.path, tmp_path, "list", "--due-by", "2026-12-21")
    assert "Send report" not in taskpad_cli(
        taskpad.path, tmp_path, "list", "--due-by", "2026-12-20"
    )


def test_agent_can_find_the_cause_the_readme_and_the_commit(taskpad):
    toolbox = ToolBox(github=taskpad.github, owner="a", name="taskpad", checkout=taskpad.path)

    def use(tool, **arguments):
        result = toolbox.run(tool, json.dumps(arguments))
        assert result.error is None
        return result.output

    assert "taskpad/filters.py" in use("search_code", query="def due_by")
    assert "t.due < day" in use("read_file", path="taskpad/filters.py")
    assert "the date itself is included" in use("read_file", path="README.md")
    assert "docs/storage.md" in use("search_code", query="TASKPAD_FILE")
    commits = json.loads(use("list_recent_commits"))
    [suspect] = [c for c in commits if "due date" in c["message"]]
    patch = json.loads(use("get_commit", sha=suspect["sha"]))["files"][0]["patch"]
    assert "t.due <= day" in patch and "t.due < day" in patch


def test_history_starts_without_the_bug_and_names_nobody(taskpad):
    log = subprocess.run(
        ["git", "log", "--format=%an <%ae>"],
        cwd=taskpad.path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()

    assert log == ["taskpad <taskpad@example.invalid>"] * 3


def test_building_over_an_existing_folder_is_refused(taskpad):
    with pytest.raises(SystemExit, match="already exists"):
        taskpad.build(taskpad.path)
