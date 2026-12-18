"""Runs slow work in the background, one job at a time, so requests can be answered at once.

Waiting jobs live in memory only. If the app is killed they are lost, but their runs are still in
the database, and fail_abandoned_runs closes them at the next start.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

logger = logging.getLogger(__name__)


class RunWorker:
    def __init__(self):
        # One thread: several runs at once would share the same few free LLM calls a minute.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="triage")
        self.stopping = threading.Event()  # Jobs check this and finish early.

    def submit(self, job: Callable[[], None]) -> None:
        # A copy of the context, so the job's log lines keep the ID of the request that started it.
        self._executor.submit(copy_context().run, self._run, job)

    def _run(self, job: Callable[[], None]) -> None:
        try:
            job()
        except Exception:
            # Nobody is waiting for an answer, so without this line the error would vanish.
            logger.exception("background job crashed")

    def stop(self) -> None:
        """Ask jobs to finish early, then wait for them."""
        self.stopping.set()
        self._executor.shutdown(wait=True)
