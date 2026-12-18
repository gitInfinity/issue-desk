from pydantic import BaseModel, Field


class DecisionRequest(BaseModel):
    note: str | None = Field(
        None, max_length=500, description="Optional reason, kept in the audit."
    )
