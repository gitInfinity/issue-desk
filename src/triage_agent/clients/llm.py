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
FIRST_PAUSE_SECONDS = 20.0  # Before trying every model again. Doubles each time.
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


def account_pause(error: openai.RateLimitError) -> float:
    """Seconds until our own limit, shared by all free models, starts again.

    0 if only this model is busy: then another model may still answer.
    """
    # OpenRouter puts these in the response's headers, in the body, or in both.
    body = error.body if isinstance(error.body, dict) else {}
    metadata = body.get("metadata")
    inner = metadata.get("headers") if isinstance(metadata, dict) else None
    headers = httpx2.Headers(
        {k: str(v) for k, v in inner.items()} if isinstance(inner, dict) else {}
    )
    headers.update(error.response.headers)
    if headers.get("X-RateLimit-Remaining") != "0":
        return 0.0
    # The reset time is in milliseconds since 1970.
    reset = number(headers.get("X-RateLimit-Reset")) / 1000 - time.time()
    return max(number(headers.get("Retry-After")), reset)


def number(text: str | None) -> float:
    try:
        value = float(text or 0)
    except ValueError:
        return 0.0
    return value if 0 < value < 1e15 else 0.0  # Also refuses "nan" and "inf".


class LLMClient:
    """Calls free models, slowly enough not to use up our limits.

    When a model fails, the next one in the list is asked, and we stay with the one that answers.
    When all fail we give up, and the next call waits a while. One thread at a time: the worker
    runs one job at a time.
    """

    def __init__(
        self,
        api_key: str,
        models: list[str],
        http_client: httpx2.Client | None = None,
        max_retries: int = 0,  # How often to go through all the models again, after a pause.
        seconds_between_calls: float = SECONDS_BETWEEN_CALLS,
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[float], bool] | None = None,  # Returns True if the app is stopping.
    ):
        if not models:
            raise ValueError("at least one model is needed")
        if not all(model.endswith(":free") for model in models):  # Others would cost money.
            raise ValueError("only free models are allowed: every name must end in :free")
        self._models = list(models)  # The one in use is first.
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
            max_retries=0,  # The SDK would ask the same model again. We ask the next one.
            http_client=http_client,
        )

    @property
    def model(self) -> str:
        """The model in use now. It changes when a model fails."""
        return self._models[0]

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        """Send the conversation so far and get the next message. Tries every model if needed."""
        only_limited, last_error = True, None
        for attempt in range(self._max_retries + 1):
            if attempt:
                self._no_call_for(FIRST_PAUSE_SECONDS * 2 ** (attempt - 1))
            for _ in range(len(self._models)):
                self._wait_for_turn()
                try:
                    return self._call(messages, tools)
                except LLMError as error:
                    last_error, cause = error, error.__cause__
                if isinstance(cause, openai.APIStatusError) and cause.status_code in (401, 402):
                    raise last_error  # Our key or account is the problem, whichever model we ask.
                only_limited = only_limited and isinstance(last_error, LLMRateLimited)
                if isinstance(cause, openai.RateLimitError):
                    pause = account_pause(cause)
                    self._no_call_for(pause)
                    if pause > MAX_PAUSE_SECONDS:
                        self._wait_for_turn()  # Fails, saying when to try again.
                self._models.append(self._models.pop(0))
        self._no_call_for(COOLDOWN_SECONDS)
        kind = LLMRateLimited if only_limited else LLMError
        raise kind(
            f"no free model answered (tried {len(self._models)}): {last_error}"
        ) from last_error

    def _no_call_for(self, seconds: float) -> None:
        self._next_call_at = max(self._next_call_at, self._clock() + seconds)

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
        if self.stopping.is_set() or (seconds > 0 and self._wait(seconds)):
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
