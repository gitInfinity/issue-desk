"""The tools the agent may call. All of them only read: there is no tool that changes anything.

The LLM chooses a tool and writes its arguments as JSON. Those arguments are untrusted, so each
tool checks them with a Pydantic model before running.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_core import to_jsonable_python

from triage_agent.clients.git import GitError
from triage_agent.clients.github import GitHubClient, GitHubError
from triage_agent.services.code_search import read_file, search_code

logger = logging.getLogger(__name__)

MAX_OUTPUT_CHARS = 8_000  # About 2,000 tokens, so one tool result can't fill the LLM's context.


NO_MATCHES = (
    "No matches. The query is plain text, not a pattern: try one shorter word, or a name the code "
    "might use, such as StatusBar."
)


def describe(error: ValidationError, whole: str) -> str:
    """What was wrong, field by field, without echoing the input. `whole` names the top level."""
    return "; ".join(
        f"{'.'.join(map(str, e['loc'])) or whole}: {e['msg']}"
        for e in error.errors(include_input=False)
    )


class ToolArgs(BaseModel):
    # Say so when the LLM uses an option we don't have. Ignoring it would give misleading results.
    model_config = ConfigDict(extra="forbid")


class SearchCodeArgs(ToolArgs):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="Plain text to look for. Not a pattern: | and * have no special meaning.",
    )
    # A plain string, not "str | None": a free model sent the null default as the text "None".
    path: str = Field(
        "",
        max_length=500,
        description=(
            "Optional. Only search this folder or file, relative to the repository's top folder, "
            'like "src/editor". Empty searches everything.'
        ),
    )


class ReadFileArgs(ToolArgs):
    path: str = Field(description="File path, as returned by search_code.")
    start: int = Field(1, ge=1, description="First line to read.")
    end: int | None = Field(None, ge=1, description="Last line to read. At most 200 lines.")


class RecentCommitsArgs(ToolArgs):
    limit: int = Field(10, ge=1, le=30, description="How many of the newest commits.")


class GetCommitArgs(ToolArgs):
    sha: str = Field(
        pattern=r"^[0-9a-f]{7,40}$", description="Commit SHA from list_recent_commits."
    )


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]
    run: Callable[[BaseModel], object]


@dataclass(frozen=True)
class ToolResult:
    output: str  # JSON text for the LLM. Empty if the call failed.
    error: str | None = None


class ToolBox:
    """The tools for one repository. The LLM can't choose which repository: we fixed it here."""

    def __init__(self, github: GitHubClient, owner: str, name: str, checkout: Path):
        tools = [
            Tool(
                "search_code",
                "Find lines in the repository's code that contain some text. Ignores case.",
                SearchCodeArgs,
                lambda a: search_code(checkout, a.query, a.path or None) or NO_MATCHES,
            ),
            Tool(
                "read_file",
                "Read lines from a file in the repository, with line numbers.",
                ReadFileArgs,
                lambda a: read_file(checkout, a.path, a.start, a.end),
            ),
            Tool(
                "list_recent_commits",
                "List the newest commits on the default branch: SHA, date and message.",
                RecentCommitsArgs,
                lambda a: github.list_recent_commits(owner, name, a.limit),
            ),
            Tool(
                "get_commit",
                "Show one commit and the changes it made to each file.",
                GetCommitArgs,
                lambda a: github.get_commit(owner, name, a.sha),
            ),
        ]
        self._tools = {tool.name: tool for tool in tools}

    def definitions(self) -> list[dict]:
        """The tools described in the format OpenAI-compatible APIs expect."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.arguments.model_json_schema(),
                },
            }
            for tool in self._tools.values()
        ]

    def run(self, name: str, arguments: str) -> ToolResult:
        """Run one tool call. Mistakes come back as an error the LLM can read and correct."""
        started = time.perf_counter()
        result = self._run(name, arguments)
        shown_name = name if name in self._tools else "(unknown)"  # The LLM may invent names.
        duration_ms = (time.perf_counter() - started) * 1000
        if result.error is None:
            logger.info(
                "tool %s ok output_chars=%s duration_ms=%.1f",
                shown_name,
                len(result.output),
                duration_ms,
            )
        else:
            # A warning, not an error: the LLM sees the reason too and can try again.
            logger.warning(
                "tool %s failed: %r duration_ms=%.1f", shown_name, result.error, duration_ms
            )
        return result

    def _run(self, name: str, arguments: str) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult("", f"unknown tool; use one of: {', '.join(self._tools)}")
        try:
            parsed = tool.arguments.model_validate(json.loads(arguments or "{}"))
        except ValidationError as error:
            return ToolResult("", f"invalid arguments: {describe(error, 'arguments')}")
        except (ValueError, RecursionError):  # Not JSON, or absurdly large or deeply nested.
            return ToolResult("", "arguments are not valid JSON")
        try:
            output = json.dumps(to_jsonable_python(tool.run(parsed)), ensure_ascii=False)
        except (ValueError, GitHubError, GitError) as error:
            return ToolResult("", str(error))
        if len(output) > MAX_OUTPUT_CHARS:
            output = output[:MAX_OUTPUT_CHARS] + " ...[cut: too long]"
        return ToolResult(output)
