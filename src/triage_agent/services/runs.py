"""A triage run's life: queued -> running -> completed or failed. No other moves are allowed.

Each move is a conditional UPDATE ("set running WHERE status is queued"), so if two workers try
the same move at once, only one succeeds. Checking the status in Python first would not be enough.
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from triage_agent.agent.result import TriageResult
from triage_agent.models import AuditEvent, Issue, TriageRun

logger = logging.getLogger(__name__)

ALLOWED_MOVES = {
    "queued": {"running", "failed"},  # failed: the run was abandoned before it started.
    "running": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}
UNFINISHED = ("queued", "running")
MAX_ERROR_CHARS = 1_000


class InvalidTransition(Exception):
    pass


class AlreadyTriaging(Exception):
    pass


def create_run(session: Session, issue: Issue) -> TriageRun:
    """A new, queued run with its own copy of the issue as it is now.

    The database allows one unfinished run per issue, which also settles two clicks at once.
    """
    run_id = session.scalar(
        insert(TriageRun)
        .values(issue_id=issue.id, issue_title=issue.title, issue_body=issue.body)
        .on_conflict_do_nothing()
        .returning(TriageRun.id)
    )
    if run_id is None:
        unfinished = session.scalar(
            select(TriageRun.id).where(
                TriageRun.issue_id == issue.id, TriageRun.status.in_(UNFINISHED)
            )
        )
        raise AlreadyTriaging(f"run {unfinished} is already triaging this issue")
    run = session.get_one(TriageRun, run_id)
    logger.info("run %s created for issue_id=%s", run.id, issue.id)
    return run


def start_run(session: Session, run: TriageRun, commit_sha: str, model: str) -> None:
    move(session, run, "running", commit_sha=commit_sha, model=model, started_at=now())


def complete_run(session: Session, run: TriageRun, result: TriageResult) -> None:
    move(
        session,
        run,
        "completed",
        category=result.category,
        confidence=result.confidence,
        duplicate_of_number=result.duplicate_of,
        reasoning=result.reasoning,
        finished_at=now(),
    )


def fail_run(session: Session, run: TriageRun, error: str) -> None:
    move(session, run, "failed", error=error[:MAX_ERROR_CHARS], finished_at=now())


def fail_abandoned_runs(session: Session) -> int:
    """Close runs left queued or running when the app stopped. Call once, at startup.

    Assumes one copy of the app: with several, this would also close runs that another copy is
    still working on. The grown-up version records which worker owns a run and when it last
    reported progress.
    """
    runs = session.scalars(select(TriageRun).where(TriageRun.status.in_(UNFINISHED)))
    count = 0
    for run in runs.all():
        try:
            fail_run(session, run, "abandoned: the app stopped while this run was in progress")
            count += 1
        except InvalidTransition:
            pass  # It finished in the meantime.
    session.commit()
    if count:
        logger.warning("marked %s abandoned runs as failed", count)
    return count


def move(
    session: Session, run: TriageRun, new_status: str, actor: str = "system", **changes
) -> None:
    old_status = run.status
    if new_status not in ALLOWED_MOVES[old_status]:
        raise InvalidTransition(f"run {run.id} cannot go from {old_status} to {new_status}")
    moved_id = session.scalar(
        update(TriageRun)
        .where(TriageRun.id == run.id, TriageRun.status == old_status)
        .values(status=new_status, **changes)
        .returning(TriageRun.id)
        .execution_options(synchronize_session=False)
    )
    if moved_id is None:  # Someone else moved it first.
        raise InvalidTransition(f"run {run.id} is no longer {old_status}")
    # Same transaction as the change: neither can be saved without the other.
    session.add(
        AuditEvent(
            run_id=run.id,
            actor=actor,
            event_type="run_status_changed",
            old_status=old_status,
            new_status=new_status,
        )
    )
    session.refresh(run)
    logger.info("run %s %s -> %s", run.id, old_status, new_status)


def now() -> datetime:
    return datetime.now(UTC)
