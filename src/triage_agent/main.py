"""Builds the app from its parts. No endpoints or business logic here."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from triage_agent.api import actions, health, pages, repositories, triage_runs
from triage_agent.api.errors import add_error_handlers
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.github_writer import GitHubWriter
from triage_agent.clients.llm import LLMClient
from triage_agent.core.config import Settings
from triage_agent.core.logging_config import log_requests, setup_logging
from triage_agent.db.engine import create_db_engine
from triage_agent.services.actions import fail_interrupted_actions
from triage_agent.services.runs import fail_abandoned_runs
from triage_agent.services.worker import RunWorker

settings = Settings()
setup_logging(settings.log_level)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Runs once when the server starts (before yield) and once when it stops (after)."""
    try:
        with Session(app.state.engine) as session:
            fail_abandoned_runs(session)
            fail_interrupted_actions(session)
    except OperationalError:
        # Start anyway: /ready reports the problem, and the cleanup runs at the next start.
        logger.error("startup cleanup skipped: database unavailable")
    app.state.worker = RunWorker()  # After the cleanup, so it can't close a new run.
    if app.state.llm is not None:
        app.state.llm.stopping = app.state.worker.stopping  # Stopping the app ends a pause.
    yield
    app.state.worker.stop()  # First: its job still uses everything closed below.
    app.state.github.close()
    if app.state.writer is not None:
        app.state.writer.close()
    app.state.engine.dispose()
    logger.info("shut down cleanly")


app = FastAPI(title="Issue Desk", lifespan=lifespan)
app.state.engine = create_db_engine(settings.database_url.get_secret_value())
github_token = settings.github_token.get_secret_value() if settings.github_token else None
app.state.github = GitHubClient(token=github_token)
app.state.checkout_dir = settings.checkout_dir
app.state.llm = (
    LLMClient(
        api_key=settings.openrouter_api_key.get_secret_value(),
        models=settings.llm_models,
        seconds_between_calls=settings.llm_seconds_between_calls,
    )
    if settings.openrouter_api_key
    else None  # The app still starts; only triage needs a key.
)
app.state.worker = None  # lifespan creates it when the server starts.
app.state.max_llm_calls = settings.max_llm_calls
app.state.writer = (
    GitHubWriter(settings.sandbox_github_token.get_secret_value(), settings.sandbox_repository)
    if settings.sandbox_github_token and settings.sandbox_repository
    else None  # Nothing on GitHub can be changed.
)
app.state.approval_key = settings.approval_key
app.state.approver_name = settings.approver_name
app.middleware("http")(log_requests)
add_error_handlers(app)
app.include_router(health.router)
app.include_router(repositories.router)
app.include_router(triage_runs.router)
app.include_router(actions.router)
app.include_router(pages.router)
app.mount("/static", pages.static_files, name="static")
