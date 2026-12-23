"""Turns errors that endpoints don't handle into clear responses. Details go to the logs only."""

import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, TimeoutError

from triage_agent.api.dependencies import (
    ApprovalsNotConfigured,
    LLMNotConfigured,
    SandboxNotConfigured,
)
from triage_agent.clients.github import GitHubError, GitHubRateLimited, NotFoundOnGitHub
from triage_agent.core.logging_config import error_chain
from triage_agent.schemas.error import ErrorResponse
from triage_agent.services.actions import ActionNotAllowed, ActionNotFound, IssueChanged
from triage_agent.services.runs import AlreadyTriaging, InvalidTransition

logger = logging.getLogger(__name__)


def error_response(status_code: int, detail: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(ErrorResponse(detail=detail).model_dump(), status_code, headers)


def database_unavailable(request: Request, error: Exception) -> JSONResponse:
    """Postgres can't be reached, or every connection in the pool is busy."""
    logger.error("database unavailable: %r", str(getattr(error, "orig", None) or error))
    return error_response(503, "The database is unavailable. Try again shortly.")


def not_found_on_github(request: Request, error: Exception) -> JSONResponse:
    return error_response(404, str(error))


def github_rate_limited(request: Request, error: Exception) -> JSONResponse:
    """Our limit at GitHub, not the caller's limit with us, so 503 rather than 429."""
    assert isinstance(error, GitHubRateLimited)  # Registered only for this error.
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    return error_response(503, "GitHub's rate limit was reached. Try again later.", headers)


def github_failed(request: Request, error: Exception) -> JSONResponse:
    """502 Bad Gateway: a service we depend on failed. The client already logged the cause."""
    return error_response(502, "GitHub could not be reached or failed. Try again later.")


def action_not_found(request: Request, error: Exception) -> JSONResponse:
    return error_response(404, "Proposed action not found.")


def refusal(status_code: int):
    """A handler that logs why the request was refused, and answers with the error's message."""

    def handler(request: Request, error: Exception) -> JSONResponse:
        logger.warning("refused: %s", error_chain(error))
        return error_response(status_code, str(error))

    return handler


async def invalid_input(request: Request, error: Exception) -> JSONResponse:
    """FastAPI's usual 422 answer. We log which fields were wrong, never what was sent."""
    assert isinstance(error, RequestValidationError)  # Registered only for this error.
    problems = [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in error.errors()]
    logger.warning("invalid input: %r", problems)
    return await request_validation_exception_handler(request, error)


def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    """A bug. Not logged here, because Uvicorn already logs the full traceback."""
    return error_response(500, "Internal server error.")


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, invalid_input)
    app.add_exception_handler(OperationalError, database_unavailable)
    app.add_exception_handler(TimeoutError, database_unavailable)
    # The most specific error wins, so a subclass can have its own answer.
    app.add_exception_handler(NotFoundOnGitHub, not_found_on_github)
    app.add_exception_handler(GitHubRateLimited, github_rate_limited)
    app.add_exception_handler(GitHubError, github_failed)
    app.add_exception_handler(ActionNotFound, action_not_found)
    for error in (LLMNotConfigured, ApprovalsNotConfigured, SandboxNotConfigured):
        app.add_exception_handler(error, refusal(503))
    app.add_exception_handler(ActionNotAllowed, refusal(403))
    # 409 Conflict: the request was fine, but the thing has already moved on.
    for error in (InvalidTransition, IssueChanged, AlreadyTriaging):
        app.add_exception_handler(error, refusal(409))
    app.add_exception_handler(Exception, unexpected_error)
