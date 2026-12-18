from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from triage_agent.api.dependencies import get_github, get_session, get_writer, require_approver
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.github_writer import GitHubWriter
from triage_agent.schemas.action import DecisionRequest
from triage_agent.schemas.error import ErrorResponse
from triage_agent.schemas.triage_run import ProposedActionResponse
from triage_agent.services.actions import (
    ActionNotFound,
    decide_action,
    execute_action,
    list_actions,
)

router = APIRouter(tags=["proposed actions"], responses={503: {"model": ErrorResponse}})

Status = Literal["pending", "approved", "rejected", "executing", "succeeded", "failed"]
DECISION_ERRORS = {
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
}


@router.get("/proposed-actions")
def get_proposed_actions(
    session: Annotated[Session, Depends(get_session)], status: Status | None = None
) -> list[ProposedActionResponse]:
    """Drafted changes, oldest first. Use status=pending to see what is waiting for approval."""
    return [ProposedActionResponse.model_validate(a) for a in list_actions(session, status)]


@router.post("/proposed-actions/{action_id}/approve", responses=DECISION_ERRORS)
def approve(
    session: Annotated[Session, Depends(get_session)],
    approver: Annotated[str, Depends(require_approver)],
    action_id: Annotated[int, Path(gt=0)],
    decision: DecisionRequest | None = None,
) -> ProposedActionResponse:
    """Approve exactly this payload. Approving doesn't carry it out yet."""
    return decide(session, action_id, True, approver, decision)


@router.post("/proposed-actions/{action_id}/reject", responses=DECISION_ERRORS)
def reject(
    session: Annotated[Session, Depends(get_session)],
    approver: Annotated[str, Depends(require_approver)],
    action_id: Annotated[int, Path(gt=0)],
    decision: DecisionRequest | None = None,
) -> ProposedActionResponse:
    """Reject the action. It can never be carried out."""
    return decide(session, action_id, False, approver, decision)


@router.post(
    "/proposed-actions/{action_id}/execute",
    responses=DECISION_ERRORS | {403: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
def execute(
    session: Annotated[Session, Depends(get_session)],
    approver: Annotated[str, Depends(require_approver)],
    github: Annotated[GitHubClient, Depends(get_github)],
    writer: Annotated[GitHubWriter, Depends(get_writer)],
    action_id: Annotated[int, Path(gt=0)],
) -> ProposedActionResponse:
    """Carry out an approved action on the sandbox repository. This changes GitHub.

    Refused if the issue was edited after the agent read it. If GitHub fails to make the change,
    the action is returned with status "failed" and the reason in "error".
    """
    try:
        action = execute_action(session, action_id, github, writer, approver)
    except ActionNotFound as error:
        raise HTTPException(status_code=404, detail="Proposed action not found.") from error
    return ProposedActionResponse.model_validate(action)


def decide(session, action_id, approve, approver, decision) -> ProposedActionResponse:
    try:
        action = decide_action(
            session, action_id, approve, approver, decision.note if decision else None
        )
    except ActionNotFound as error:
        raise HTTPException(status_code=404, detail="Proposed action not found.") from error
    return ProposedActionResponse.model_validate(action)
