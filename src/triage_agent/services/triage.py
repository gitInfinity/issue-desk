"""Runs one triage from start to finish and records every step in the database."""

import logging
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from triage_agent.agent.loop import MAX_LLM_CALLS, AgentGaveUp, triage
from triage_agent.agent.tools import ToolBox
from triage_agent.clients.git import Checkout, GitError
from triage_agent.clients.github import GitHubClient, GitHubError
from triage_agent.clients.llm import LLMClient, LLMError
from triage_agent.core.logging_config import error_chain, log_work
from triage_agent.models import Issue, Repository, RunStep, TriageRun
from triage_agent.services.actions import draft_actions
from triage_agent.services.runs import complete_run, create_run, fail_run, start_run

logger = logging.getLogger(__name__)

# Failures we expect from the outside world. Anything else is a bug and is raised again.
EXPECTED_FAILURES = (GitError, GitHubError, LLMError, AgentGaveUp)
MAX_EARLIER_ISSUES = 50

CheckoutUpdater = Callable[[str, str], Checkout]


def triage_issue(
    session: Session,
    issue: Issue,
    github: GitHubClient,
    llm: LLMClient,
    update_checkout: CheckoutUpdater,
    max_llm_calls: int = MAX_LLM_CALLS,
) -> TriageRun:
    """Triage one issue. Returns the run, completed or failed.

    Commits after every step, so progress is saved and no database transaction stays open while
    we wait for git, GitHub or the LLM.
    """
    repository = session.get_one(Repository, issue.repository_id)
    owner, name = repository.owner, repository.name
    issue_number = issue.number
    earlier = earlier_issues(session, issue)
    run = create_run(session, issue)
    # Read before the commit: afterwards SQLAlchemy reloads fields on first use, which would open
    # a transaction and keep it open while we wait. The title and text are the run's snapshot.
    run_id, title, body = run.id, run.issue_title, run.issue_body
    session.commit()
    with log_work(f"run={run_id}"):
        try:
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
    return run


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


def list_steps(session: Session, run_id: int) -> list[RunStep]:
    return list(
        session.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.sequence))
    )
