"""The answer the agent must give. The LLM writes it; this model decides if it is acceptable."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

Category = Literal["bug", "feature", "question", "duplicate"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class TriageResult(BaseModel):
    category: Category
    confidence: float = Field(ge=0, le=1, description="0 = guessing, 1 = certain.")
    duplicate_of: int | None = Field(
        None, ge=1, description="The earlier issue's number. Required when category is duplicate."
    )
    reasoning: str = Field(min_length=1, max_length=2_000, description="Why, citing evidence.")
    labels: list[Label] = Field(max_length=5, description="Labels to add, at most 5.")
    reply: str = Field(min_length=1, max_length=4_000, description="A reply to post on the issue.")
    fix_plan: str | None = Field(
        None, max_length=8_000, description="For a bug or feature: which files to change and how."
    )

    @model_validator(mode="after")
    def has_no_null_characters(self) -> Self:
        """Postgres can't store them, and they mean nothing in text."""
        if any(
            "\0" in text for text in (self.reasoning, self.reply, self.fix_plan or "", *self.labels)
        ):
            raise ValueError("null characters are not allowed")
        return self

    @model_validator(mode="after")
    def labels_are_the_category_or_needs_info(self) -> Self:
        """Other labels may not exist in the repository, and adding them would create them."""
        if not set(self.labels) <= {self.category, "needs-info"}:
            raise ValueError(f"labels may only be {self.category!r} and 'needs-info'")
        return self

    @model_validator(mode="after")
    def duplicate_needs_a_number(self) -> Self:
        if (self.category == "duplicate") != (self.duplicate_of is not None):
            raise ValueError("duplicate_of is required for a duplicate, and only for a duplicate")
        return self
