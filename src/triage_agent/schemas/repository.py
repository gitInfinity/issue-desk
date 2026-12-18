from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # Can be built from a database row object.

    id: int
    owner: str
    name: str
    actions_allowed: bool
    created_at: datetime
