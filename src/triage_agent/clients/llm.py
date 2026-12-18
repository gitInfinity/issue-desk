"""Talks to an LLM through OpenRouter, using the OpenAI SDK. Free models only (see the spec)."""

import logging
import time
from dataclasses import dataclass, field

import httpx2
import openai

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1"


class LLMError(Exception):
    """The LLM couldn't give us an answer."""


class LLMRateLimited(LLMError):
    """Free models allow a limited number of requests per minute and per day."""


def storable(text: str) -> str:
    """Replace the characters that Postgres or UTF-8 can't hold: null and half characters."""
    return text.encode("utf-8", "replace").decode("utf-8").replace("\0", "\ufffd")


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text written by the LLM. Untrusted until checked.

    def __post_init__(self):
        for name in ("id", "name", "arguments"):  # setattr itself is blocked by frozen=True.
            object.__setattr__(self, name, storable(getattr(self, name)))


@dataclass(frozen=True)
class LLMReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    model: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def __post_init__(self):
        if self.content is not None:
            object.__setattr__(self, "content", storable(self.content))


def read_reply(response) -> LLMReply:
    """Keep the parts we use. Raises LLMError if there is no answer in it."""
    if not response.choices:
        # OpenRouter can report a problem inside a normal 200 response. Log its code, not its text.
        problem = getattr(response, "error", None)
        code = problem.get("code") if isinstance(problem, dict) else None
        raise LLMError(
            f"the LLM sent no answer (code {int(code)})" if code else "the LLM sent no answer"
        )
    choice, usage = response.choices[0], response.usage
    return LLMReply(
        content=choice.message.content,
        tool_calls=[
            ToolCall(
                id=call.id
                or f"call_{number}",  # Some models leave it out, but we must refer to it.
                name=call.function.name,
                arguments=call.function.arguments or "",
            )
            for number, call in enumerate(choice.message.tool_calls or [])
        ],
        finish_reason=choice.finish_reason,
        model=response.model,
        prompt_tokens=usage.prompt_tokens if usage else None,
        completion_tokens=usage.completion_tokens if usage else None,
    )


class LLMClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        http_client: httpx2.Client | None = None,
        max_retries: int = 2,  # The SDK retries timeouts, 429 and 5xx, waiting longer each time.
    ):
        if not model.endswith(":free"):  # Anything else would cost money.
            raise ValueError("only free models are allowed: the name must end in :free")
        self.model = model
        self._client = openai.OpenAI(
            api_key=api_key,
            base_url=OPENROUTER_URL,
            timeout=60,  # Seconds. Free models can be slow, but never wait forever.
            max_retries=max_retries,
            http_client=http_client,
        )

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        """Send the conversation so far and get the model's next message."""
        started = time.perf_counter()
        extra = {"tools": tools} if tools else {}
        try:
            response = self._client.chat.completions.create(
                model=self.model, messages=messages, temperature=0, **extra
            )
            reply = read_reply(response)
        except openai.RateLimitError as error:
            logger.warning("LLM call model=%s failed: rate limited", self.model)
            raise LLMRateLimited("the LLM's rate limit was reached") from error
        except openai.APIError as error:
            status = getattr(error, "status_code", None)
            logger.error(
                "LLM call model=%s failed: %s status=%s", self.model, type(error).__name__, status
            )
            raise LLMError(f"the LLM call failed: {type(error).__name__}") from error
        except (ValueError, TypeError, AttributeError) as error:
            logger.error(
                "LLM call model=%s failed: unreadable answer: %s", self.model, type(error).__name__
            )
            raise LLMError("the LLM sent an answer we could not read") from error
        except LLMError as error:
            logger.error("LLM call model=%s failed: %s", self.model, error)
            raise
        # Never the prompt or the answer: both can contain untrusted text from issues.
        logger.info(
            "LLM call model=%s finish=%s tool_calls=%s prompt_tokens=%s completion_tokens=%s "
            "duration_ms=%.1f",
            self.model,
            reply.finish_reason,
            len(reply.tool_calls),
            reply.prompt_tokens,
            reply.completion_tokens,
            (time.perf_counter() - started) * 1000,
        )
        return reply
