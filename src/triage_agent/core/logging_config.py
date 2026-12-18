"""Logging setup. Everywhere else, just use logging.getLogger(__name__)."""

import logging
import sys
import time
from contextvars import ContextVar
from uuid import uuid4

from fastapi import Request

logger = logging.getLogger(__name__)

# Holds the current request's ID. Requests running at the same time each see their own value.
request_id: ContextVar[str] = ContextVar("request_id", default="-")


class AddRequestId(logging.Filter):
    """Put the current request ID on every log line."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


def build_handler(stream) -> logging.Handler:
    handler = logging.StreamHandler(stream)
    handler.addFilter(AddRequestId())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s")
    )
    return handler


def setup_logging(level: str) -> None:
    """Call once, at startup."""
    logging.basicConfig(level=level, handlers=[build_handler(sys.stdout)], force=True)

    # Give Uvicorn's messages the same format. log_requests() replaces its access log.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # Our GitHub client logs each call once, without query strings. Keep only httpx2's warnings.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)


async def log_requests(request: Request, call_next):
    """Log one line per request. Never logs headers, bodies or query strings."""
    request_id.set(uuid4().hex[:8])
    started = time.perf_counter()
    status = 500  # What the client gets if the code below crashes.
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        # %r escapes control characters a caller may have hidden in the path.
        logger.log(
            logging.ERROR if status >= 500 else logging.INFO,
            "%s %r status=%s duration_ms=%.1f",
            request.method,
            request.url.path,
            status,
            (time.perf_counter() - started) * 1000,
        )
