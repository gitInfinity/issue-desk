from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from triage_agent.api.dependencies import (
    SessionFactory,
    get_checkout_updater,
    get_github,
    get_llm,
    get_max_llm_calls,
    get_session,
    get_session_factory,
    get_worker,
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
from triage_agent.services.triage import (
    CheckoutUpdater,
    get_run,
    list_steps,
    perform_run,
    queue_run,
)
from triage_agent.services.worker import RunWorker

router = APIRouter(tags=["triage runs"], responses={503: {"model": ErrorResponse}})


@router.post(
    "/issues/{issue_id}/triage-runs",
    status_code=202,  # Accepted: the work is not finished yet.
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def post_triage_run(
    session: Annotated[Session, Depends(get_session)],
    new_session: Annotated[SessionFactory, Depends(get_session_factory)],
    worker: Annotated[RunWorker, Depends(get_worker)],
    github: Annotated[GitHubClient, Depends(get_github)],
    llm: Annotated[LLMClient, Depends(get_llm)],
    update_checkout: Annotated[CheckoutUpdater, Depends(get_checkout_updater)],
    max_llm_calls: Annotated[int, Depends(get_max_llm_calls)],
    issue_id: Annotated[int, Path(gt=0)],
) -> TriageRunResponse:
    """Start triaging one stored issue, and return the run straight away. Changes nothing on GitHub.

    The work goes on in the background, one run at a time, and can take a few minutes. Look at
    `GET /triage-runs/{id}` until the status is "completed", or "failed" with the reason in "error".
    """
    issue = session.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found.")
    run = queue_run(session, issue)
    run_id = run.id

    def job() -> None:
        with new_session() as background_session:  # The request's own session is closed by then.
            perform_run(
                background_session,
                run_id,
                github,
                llm,
                update_checkout,
                max_llm_calls,
                worker.stopping,
            )

    worker.submit(job)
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
