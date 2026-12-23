from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

RunStatus = Literal["queued", "running", "completed", "failed"]
ActionStatus = Literal["pending", "approved", "rejected", "executing", "succeeded", "failed"]


class RunStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence: int
    kind: Literal["llm_call", "tool_call"]
    name: str
    input: dict[str, Any]
    output: dict[str, Any] | None
    error: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    duration_ms: int


class ProposedActionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    action_type: Literal["add_labels", "post_reply", "open_fix_plan_pr"]
    payload: dict[str, Any]
    status: ActionStatus
    decided_by: str | None
    decided_at: datetime | None
    result_url: str | None
    error: str | None
    created_at: datetime


class TriageRunSummary(BaseModel):
    """One run in a list: which issue it is about, and where its drafts stand. No steps."""

    id: int
    status: RunStatus
    category: str | None
    confidence: float | None
    duplicate_of_number: int | None
    error: str | None
    created_at: datetime
    repository_id: int
    repository: str  # owner/name
    actions_allowed: bool
    issue_id: int
    issue_number: int
    issue_title: str
    actions: list[ProposedActionResponse]


class TriageRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    issue_id: int
    # The issue as the agent read it. It may have been edited on GitHub since.
    issue_title: str
    issue_body: str | None
    status: RunStatus
    commit_sha: str | None
    model: str | None
    category: str | None
    confidence: float | None
    duplicate_of_number: int | None
    reasoning: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    steps: list[RunStepResponse] = []
    actions: list[ProposedActionResponse] = []


class HistoryEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    at: datetime
    actor: str
    what: str
    action_id: int | None
    error: str | None
    details: dict[str, Any]
