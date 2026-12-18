"""Things endpoints can ask for with Depends()."""

from collections.abc import Iterator
from functools import partial
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from triage_agent.clients.git import update_checkout
from triage_agent.clients.github import GitHubClient
from triage_agent.clients.llm import LLMClient


class LLMNotConfigured(Exception):
    pass


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_github(request: Request) -> GitHubClient:
    return request.app.state.github


def get_llm(request: Request) -> LLMClient:
    if request.app.state.llm is None:
        raise LLMNotConfigured()
    return request.app.state.llm


def get_checkout_updater(request: Request):
    return partial(update_checkout, request.app.state.checkout_dir)


def get_session(engine: Annotated[Engine, Depends(get_engine)]) -> Iterator[Session]:
    """One session per request. Its connection goes back to the pool even if the request fails."""
    with Session(engine) as session:
        yield session
