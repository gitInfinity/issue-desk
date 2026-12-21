from typing import Literal

from pydantic import BaseModel


class StatusResponse(BaseModel):
    status: Literal["ok", "ready", "database unavailable"]


class SetupResponse(BaseModel):
    """Which optional parts are switched on. Never contains a key."""

    triage: bool
    approve: bool
    sandbox_repository: str | None  # The only one that approved drafts can be sent to.
