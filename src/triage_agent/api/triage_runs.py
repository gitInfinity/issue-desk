from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from triage_agent.api.dependencies import (
    get_checkout_updater,
    get_github,
    get_llm,
    get_max_llm_calls,
    get_session,
)
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.llm import LLMClient
from triage_agent.models import Issue, TriageRun
from triage_agent.schemas.error import ErrorResponse
from triage_agent.schemas.triage_run import (
    HistoryEntryResponse,
    ProposedActionResponse,
    RunStepResponse,
    TriageRunResponse,
)
from triage_agent.services.actions import list_actions
from triage_agent.services.history import get_history
from triage_agent.services.triage import CheckoutUpdater, get_run, list_steps, triage_issue

router = APIRouter(tags=["triage runs"], responses={503: {"model": ErrorResponse}})


@router.post(
    "/issues/{issue_id}/triage-runs",
    status_code=201,
    responses={404: {"model": ErrorResponse}},
)
def post_triage_run(
    session: Annotated[Session, Depends(get_session)],
    github: Annotated[GitHubClient, Depends(get_github)],
    llm: Annotated[LLMClient, Depends(get_llm)],
    update_checkout: Annotated[CheckoutUpdater, Depends(get_checkout_updater)],
    max_llm_calls: Annotated[int, Depends(get_max_llm_calls)],
    issue_id: Annotated[int, Path(gt=0)],
) -> TriageRunResponse:
    """Triage one stored issue now. Takes up to a few minutes. Reads only: changes nothing.

    A run that fails is still returned, with status "failed" and the reason in "error".
    """
    issue = session.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found.")
    run = triage_issue(session, issue, github, llm, update_checkout, max_llm_calls)
    return run_response(session, run)


@router.get("/triage-runs/{run_id}", responses={404: {"model": ErrorResponse}})
def get_triage_run(
    session: Annotated[Session, Depends(get_session)],
    run_id: Annotated[int, Path(gt=0)],
) -> TriageRunResponse:
    """One run, with every LLM call and tool call it made, in order."""
    return run_response(session, find_run(session, run_id))


@router.get("/triage-runs/{run_id}/history", responses={404: {"model": ErrorResponse}})
def get_run_history(
    session: Annotated[Session, Depends(get_session)],
    run_id: Annotated[int, Path(gt=0)],
) -> list[HistoryEntryResponse]:
    """The audit trail: everything that happened, oldest first, with who did it."""
    history = get_history(session, find_run(session, run_id))
    return [HistoryEntryResponse.model_validate(entry) for entry in history]


def find_run(session: Session, run_id: int) -> TriageRun:
    run = get_run(session, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Triage run not found.")
    return run


def run_response(session: Session, run: TriageRun) -> TriageRunResponse:
    response = TriageRunResponse.model_validate(run)
    response.steps = [RunStepResponse.model_validate(s) for s in list_steps(session, run.id)]
    response.actions = [
        ProposedActionResponse.model_validate(a) for a in list_actions(session, run_id=run.id)
    ]
    return response
