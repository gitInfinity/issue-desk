from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

# The same rule as SAFE_NAME in clients/git.py: never starts with "-" or ".".
RepositoryName = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$", max_length=100)
]


class RepositoryRequest(BaseModel):
    """Extra fields are refused, so nobody can think they switched actions on from here."""

    model_config = ConfigDict(extra="forbid")

    owner: RepositoryName
    name: RepositoryName


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # Can be built from a database row object.

    id: int
    owner: str
    name: str
    actions_allowed: bool
    created_at: datetime
