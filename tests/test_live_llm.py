"""The five example issues from the spec, with a real free model.

Not part of the normal tests: it needs OPENROUTER_API_KEY in .env, and uses up to 40 of the 50 free
requests a day. Run it with: uv run pytest -m live
"""

import json
from pathlib import Path

import pytest

from triage_agent.agent.loop import triage
from triage_agent.agent.tools import ToolBox
from triage_agent.clients.llm import LLMClient
from triage_agent.core.config import Settings

pytestmark = pytest.mark.live

SANDBOX = Path(__file__).parent.parent / "sandbox"
ISSUES = json.loads((SANDBOX / "issues.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def llm():
    settings = Settings(_env_file=".env")  # conftest.py turns .env off for other tests.
    if settings.openrouter_api_key is None:
        pytest.skip("set OPENROUTER_API_KEY in .env to test with a real model")
    return LLMClient(settings.openrouter_api_key.get_secret_value(), settings.llm_models)


@pytest.mark.parametrize("issue", ISSUES, ids=lambda issue: f"issue-{issue['number']}")
def test_example_issue_is_triaged_as_expected(llm, taskpad, issue):
    steps = []

    result = triage(
        llm,
        ToolBox(github=taskpad.github, owner="a", name="taskpad", checkout=taskpad.path),
        repository="a/taskpad",
        title=issue["title"],
        body=issue["body"],
        other_issues=[(i["number"], i["title"]) for i in ISSUES if i["number"] < issue["number"]],
        record=lambda **step: steps.append(step),
    )

    expected = issue["expected"]
    print(result.model_dump_json(indent=2))  # Shown if the test fails.
    assert result.category == expected["category"]
    assert result.duplicate_of == expected["duplicate_of"]
    assert sorted(result.labels) == sorted(expected["labels"])
    assert bool(result.fix_plan) == expected["has_fix_plan"]
    text = f"{result.reply} {result.fix_plan or ''}".lower()
    for words in expected["must_mention"]:
        assert words.lower() in text
    if "needs-info" in expected["labels"]:
        assert result.confidence <= 0.5
