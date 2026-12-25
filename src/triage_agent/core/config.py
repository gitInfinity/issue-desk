"""Everything that can differ between environments, read once at startup."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        hide_input_in_errors=True,  # A mistyped secret must not be printed in an error.
    )

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # No default: the app must be told which database to use. SecretStr prints as ****.
    database_url: SecretStr

    # Optional. Without it GitHub allows 60 requests an hour; with it, 5,000. Use a read-only token.
    github_token: SecretStr | None = None

    # Where local copies of repositories are kept, for searching their code.
    checkout_dir: Path = Path(".checkouts")

    # Optional until you triage. An OpenRouter key; only free models are used.
    openrouter_api_key: SecretStr | None = None
    # Asked in this order until one answers. Each must support tool calling. Free models change
    # often: check openrouter.ai/models. The first five finished a real triage on 2026-12-25.
    llm_models: list[str] = Field(
        [
            "nvidia/nemotron-3.5-lightning:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "recursive/flint-v1.1:free",
            "scaledown/toolcall:free",
            "particle-ai/particle-1:free",
            "z-ai/glm-5.3:free",
        ],
        min_length=1,
    )
    # A run stops after this many LLM calls. The free limit is 50 a day for all runs together.
    max_llm_calls: int = Field(8, ge=1, le=20)
    # The shortest time between two LLM calls. The free limit is 20 a minute.
    llm_seconds_between_calls: float = Field(4, ge=0, le=60)

    # Needed to approve or reject actions. Send it in the X-Approval-Key header. Without it,
    # nobody can approve, so nothing can ever change on GitHub.
    approval_key: SecretStr | None = None
    # Recorded as who decided. With one shared key, everyone who has it is this one person.
    approver_name: str = "maintainer"

    # The only repository approved actions may change, and a token that can write to it alone.
    sandbox_repository: str | None = None
    sandbox_github_token: SecretStr | None = None

    @model_validator(mode="after")
    def sandbox_needs_both(self) -> Self:
        if bool(self.sandbox_repository) != bool(self.sandbox_github_token):
            raise ValueError("set both SANDBOX_REPOSITORY and SANDBOX_GITHUB_TOKEN, or neither")
        return self
