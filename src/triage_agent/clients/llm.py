"""Talks to an LLM through OpenRouter, using the OpenAI SDK. Free models only (see the spec)."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx2
import openai

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1"

SECONDS_BETWEEN_CALLS = 4.0  # The free limit is 20 a minute, so one every 3 seconds at most.
FIRST_PAUSE_SECONDS = 20.0  # After a busy answer. Doubles each time.
COOLDOWN_SECONDS = 60.0  # After giving up, so the next run doesn't start asking at once.
MAX_PAUSE_SECONDS = 120.0  # A longer wait means the daily limit: fail now instead.


class LLMError(Exception):
    """The LLM couldn't give us an answer."""


class LLMRateLimited(LLMError):
    """Free models allow a limited number of requests per minute and per day."""


class LLMInterrupted(LLMError):
    """The app was stopped while we were waiting to call the LLM."""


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
        kind = LLMRateLimited if code == 429 else LLMError
        raise kind(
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


def requested_pause(error: openai.RateLimitError) -> float:
    """How many seconds OpenRouter asks us to wait. 0 if it doesn't say."""
    # OpenRouter puts these in the response's headers, in the body, or in both.
    body = error.body if isinstance(error.body, dict) else {}
    metadata = body.get("metadata")
    inner = metadata.get("headers") if isinstance(metadata, dict) else None
    headers = httpx2.Headers(
        {k: str(v) for k, v in inner.items()} if isinstance(inner, dict) else {}
    )
    headers.update(error.response.headers)
    pause = number(headers.get("Retry-After"))
    if headers.get("X-RateLimit-Remaining") == "0":
        # When the used-up limit starts again, in milliseconds since 1970.
        pause = max(pause, number(headers.get("X-RateLimit-Reset")) / 1000 - time.time())
    return pause


def number(text: str | None) -> float:
    try:
        value = float(text or 0)
    except ValueError:
        return 0.0
    return value if 0 < value < 1e15 else 0.0  # Also refuses "nan" and "inf".


class LLMClient:
    """Calls one free model, slowly enough not to use up its limits.

    Calls are spaced out. When the model is busy we pause before trying again, and after giving up
    the next call waits as well. One thread at a time: the worker runs one job at a time.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        http_client: httpx2.Client | None = None,
        max_retries: int = 2,  # After a timeout, a 429 or a 5xx.
        seconds_between_calls: float = SECONDS_BETWEEN_CALLS,
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[float], bool] | None = None,  # Returns True if the app is stopping.
    ):
        if not model.endswith(":free"):  # Anything else would cost money.
            raise ValueError("only free models are allowed: the name must end in :free")
        self.model = model
        self.stopping = threading.Event()  # The app replaces it, so stopping also ends a pause.
        self._max_retries = max_retries
        self._seconds_between_calls = seconds_between_calls
        self._clock = clock
        self._wait = wait or (lambda seconds: self.stopping.wait(seconds))
        self._next_call_at = clock()
        self._client = openai.OpenAI(
            api_key=api_key,
            base_url=OPENROUTER_URL,
            timeout=60,  # Seconds. Free models can be slow, but never wait forever.
            max_retries=0,  # The SDK would try again within a second or two. We pause instead.
            http_client=http_client,
        )

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        """Send the conversation so far and get the model's next message. May pause first."""
        for attempt in range(self._max_retries + 1):
            self._wait_for_turn()
            try:
                return self._call(messages, tools)
            except LLMError as error:
                cause = error.__cause__
                limited = isinstance(error, LLMRateLimited)
                if not limited and not isinstance(
                    cause, openai.APIConnectionError | openai.InternalServerError
                ):
                    raise  # Asking again would get the same answer.
                asked = requested_pause(cause) if isinstance(cause, openai.RateLimitError) else 0
                last = attempt == self._max_retries
                pause = COOLDOWN_SECONDS if last else FIRST_PAUSE_SECONDS * 2**attempt
                self._next_call_at = self._clock() + max(pause, asked)
                if last:
                    raise
        raise AssertionError("unreachable")

    def _wait_for_turn(self) -> None:
        """Pause until the next call is allowed. Fails at once if that would take too long."""
        seconds = self._next_call_at - self._clock()
        if seconds > MAX_PAUSE_SECONDS:
            again = datetime.fromtimestamp(time.time() + seconds, UTC)
            logger.warning("LLM call not made: limit used up for %.0f more seconds", seconds)
            raise LLMRateLimited(
                f"the LLM's limit is used up; try again after {again:%Y-%m-%d %H:%M} UTC"
            )
        if seconds > 0:
            logger.info("waiting %.1f seconds before the next LLM call", seconds)
            if self._wait(seconds):
                raise LLMInterrupted("the app was stopped")
        self._next_call_at = self._clock() + self._seconds_between_calls

    def _call(self, messages: list[dict], tools: list[dict]) -> LLMReply:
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
