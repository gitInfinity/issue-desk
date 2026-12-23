"""Things endpoints can ask for with Depends()."""

import logging
import secrets
from collections.abc import Callable, Iterator
from functools import partial
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from triage_agent.clients.git import update_checkout
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.github_writer import GitHubWriter
from triage_agent.clients.llm import LLMClient
from triage_agent.services.worker import RunWorker

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], Session]


class LLMNotConfigured(Exception):
    pass


class ApprovalsNotConfigured(Exception):
    pass


class SandboxNotConfigured(Exception):
    pass


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_github(request: Request) -> GitHubClient:
    return request.app.state.github


def get_llm(request: Request) -> LLMClient:
    if request.app.state.llm is None:
        raise LLMNotConfigured("Triage needs an LLM: set OPENROUTER_API_KEY in .env and restart.")
    return request.app.state.llm


def get_max_llm_calls(request: Request) -> int:
    return request.app.state.max_llm_calls


def get_worker(request: Request) -> RunWorker:
    return request.app.state.worker  # Created when the server starts.


def get_writer(request: Request) -> GitHubWriter:
    if request.app.state.writer is None:
        raise SandboxNotConfigured(
            "Carrying out actions is switched off: set SANDBOX_REPOSITORY and "
            "SANDBOX_GITHUB_TOKEN in .env and restart."
        )
    return request.app.state.writer


def get_checkout_updater(request: Request):
    return partial(update_checkout, request.app.state.checkout_dir)


def require_approver(
    request: Request, x_approval_key: Annotated[str | None, Header()] = None
) -> str:
    """The approver's name, if the request carries the right key. The key is never logged."""
    expected = request.app.state.approval_key
    if expected is None:
        raise ApprovalsNotConfigured(
            "Approvals are switched off: set APPROVAL_KEY in .env and restart."
        )
    # compare_digest takes as long for a near miss as for a wild guess, so timing reveals nothing.
    if x_approval_key is None or not secrets.compare_digest(
        x_approval_key.encode(), expected.get_secret_value().encode()
    ):
        logger.warning("approval refused: %s key", "missing" if x_approval_key is None else "wrong")
        raise HTTPException(status_code=401, detail="A valid X-Approval-Key header is required.")
    return request.app.state.approver_name


def get_session_factory(engine: Annotated[Engine, Depends(get_engine)]) -> SessionFactory:
    """For background work, which needs its own session after the request has ended."""
    return partial(Session, engine)


def get_session(
    new_session: Annotated[SessionFactory, Depends(get_session_factory)],
) -> Iterator[Session]:
    """One session per request. Its connection goes back to the pool even if the request fails."""
    with new_session() as session:
        yield session
