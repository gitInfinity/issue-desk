"""Runs one triage from start to finish and records every step in the database."""

import logging
from collections.abc import Callable
from threading import Event

from sqlalchemy import select
from sqlalchemy.orm import Session

from triage_agent.agent.loop import MAX_LLM_CALLS, AgentGaveUp, triage
from triage_agent.agent.tools import ToolBox
from triage_agent.clients.git import Checkout, GitError
from triage_agent.clients.github import GitHubClient, GitHubError
from triage_agent.clients.llm import LLMClient, LLMError
from triage_agent.core.logging_config import error_chain, log_work
from triage_agent.models import Issue, ProposedAction, Repository, RunStep, TriageRun
from triage_agent.services.actions import draft_actions
from triage_agent.services.runs import complete_run, create_run, fail_run, start_run

logger = logging.getLogger(__name__)

MAX_EARLIER_ISSUES = 50

CheckoutUpdater = Callable[[str, str], Checkout]


class RunInterrupted(Exception):
    pass


# Failures we expect from the outside world. Anything else is a bug and is raised again.
EXPECTED_FAILURES = (GitError, GitHubError, LLMError, AgentGaveUp, RunInterrupted)


def queue_run(session: Session, issue: Issue) -> TriageRun:
    """Save a new queued run. perform_run does the work, usually in the background."""
    run = create_run(session, issue)
    session.commit()
    return run


def perform_run(
    session: Session,
    run_id: int,
    github: GitHubClient,
    llm: LLMClient,
    update_checkout: CheckoutUpdater,
    max_llm_calls: int = MAX_LLM_CALLS,
    stopping: Event | None = None,
) -> None:
    """Carry out one queued run. Afterwards it is completed or failed.

    Commits after every step, so progress is saved and no database transaction stays open while
    we wait for git, GitHub or the LLM. When `stopping` is set, the run ends before its next LLM
    call.
    """
    run = session.get_one(TriageRun, run_id)
    issue = session.get_one(Issue, run.issue_id)
    repository = session.get_one(Repository, issue.repository_id)
    # Read before the commit: afterwards SQLAlchemy reloads fields on first use, which would open
    # a transaction and keep it open while we wait. The title and text are the run's snapshot.
    owner, name, issue_number = repository.owner, repository.name, issue.number
    title, body = run.issue_title, run.issue_body
    earlier = earlier_issues(session, issue)
    session.commit()

    def check_stopping() -> None:
        if stopping is not None and stopping.is_set():
            raise RunInterrupted("the app was stopped")

    with log_work(f"run={run_id}"):
        try:
            check_stopping()
            github.require_public(owner, name)  # Every time: it may have become private.
            checkout = update_checkout(owner, name)
            start_run(session, run, commit_sha=checkout.commit_sha, model=llm.model)
            session.commit()
            result = triage(
                llm,
                ToolBox(github=github, owner=owner, name=name, checkout=checkout.path),
                repository=f"{owner}/{name}",
                title=title,
                body=body,
                other_issues=earlier,
                record=step_recorder(session, run_id),
                max_llm_calls=max_llm_calls,
                before_llm_call=check_stopping,
            )
            # One transaction: a completed run always has its drafts, and drafts never exist alone.
            draft_actions(session, run_id, issue_number, title, result)
            complete_run(session, run, result)
            session.commit()
        except Exception as error:
            # Logged before saving: if the database is the problem, the reason is still somewhere.
            logger.error("triage failed: %s", error_chain(error))
            session.rollback()
            fail_run(session, run, f"{type(error).__name__}: {error}")
            session.commit()
            if not isinstance(error, EXPECTED_FAILURES):
                raise


def earlier_issues(session: Session, issue: Issue) -> list[tuple[int, str]]:
    """Issues opened before this one, newest first: the candidates for a duplicate."""
    rows = session.execute(
        select(Issue.number, Issue.title)
        .where(Issue.repository_id == issue.repository_id, Issue.number < issue.number)
        .order_by(Issue.number.desc())
        .limit(MAX_EARLIER_ISSUES)
    )
    return [(number, title) for number, title in rows]


def step_recorder(session: Session, run_id: int) -> Callable[..., None]:
    sequence = 0

    def record(**step) -> None:
        nonlocal sequence
        sequence += 1
        session.add(RunStep(run_id=run_id, sequence=sequence, **step))
        session.commit()

    return record


def get_run(session: Session, run_id: int) -> TriageRun | None:
    return session.get(TriageRun, run_id)


def list_runs(
    session: Session, limit: int, before: int | None = None, repository_id: int | None = None
) -> list[tuple[TriageRun, Issue, Repository, list[ProposedAction]]]:
    """Newest first, each with its issue, repository and drafts. `before` is a run ID."""
    query = (
        select(TriageRun, Issue, Repository)
        .join(Issue, TriageRun.issue_id == Issue.id)
        .join(Repository, Issue.repository_id == Repository.id)
        .order_by(TriageRun.id.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(TriageRun.id < before)
    if repository_id is not None:
        query = query.where(Issue.repository_id == repository_id)
    rows = session.execute(query).all()

    # One query for every run's drafts, instead of one query per run.
    drafts: dict[int, list[ProposedAction]] = {run.id: [] for run, _, _ in rows}
    for action in session.scalars(
        select(ProposedAction).where(ProposedAction.run_id.in_(drafts)).order_by(ProposedAction.id)
    ):
        drafts[action.run_id].append(action)
    return [(run, issue, repository, drafts[run.id]) for run, issue, repository in rows]


def list_steps(session: Session, run_id: int) -> list[RunStep]:
    return list(
        session.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.sequence))
    )
