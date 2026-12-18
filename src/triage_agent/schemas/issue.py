from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

IssueState = Literal["open", "closed"]


class IssueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    number: int
    title: str
    body: str | None
    state: IssueState
    github_updated_at: datetime
    fetched_at: datetime
