from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import Engine

from triage_agent.api.dependencies import get_engine
from triage_agent.db.engine import can_connect
from triage_agent.schemas.health import SetupResponse, StatusResponse

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> StatusResponse:
    """Report that the process is up. Deliberately checks nothing else."""
    return StatusResponse(status="ok")


@router.get("/ready")
def ready(response: Response, engine: Annotated[Engine, Depends(get_engine)]) -> StatusResponse:
    """Report whether the app can do useful work, which needs Postgres."""
    if can_connect(engine):
        return StatusResponse(status="ready")
    response.status_code = 503
    return StatusResponse(status="database unavailable")


@router.get("/setup")
def setup(request: Request) -> SetupResponse:
    """Which parts the settings in .env switch on, so a person can see what is missing."""
    state = request.app.state
    return SetupResponse(
        triage=state.llm is not None,
        approve=state.approval_key is not None,
        sandbox_repository=state.writer.repository if state.writer else None,
    )
