"""Proposed actions: drafting them, and the approval gate.

pending -> approved | rejected, approved -> executing -> succeeded | failed. There is no move from
pending to executing, so nothing can be carried out without a recorded approval.
"""

import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from triage_agent.agent.result import TriageResult
from triage_agent.clients.github import GitHubClient, GitHubError
from triage_agent.clients.github_writer import GitHubWriter
from triage_agent.core.logging_config import error_chain, log_work
from triage_agent.models import AuditEvent, Issue, ProposedAction, Repository, TriageRun
from triage_agent.services.runs import InvalidTransition, now

logger = logging.getLogger(__name__)


def draft_actions(
    session: Session, run_id: int, issue_number: int, issue_title: str, result: TriageResult
) -> list[ProposedAction]:
    """Pending actions for one run. The caller commits them together with the run's completion."""
    drafts = []
    if result.labels:
        drafts.append(("add_labels", {"labels": result.labels}))
    drafts.append(("post_reply", {"body": result.reply}))
    if result.fix_plan and result.category in ("bug", "feature"):
        drafts.append(
            (
                "open_fix_plan_pr",
                {
                    "title": f"Fix plan for #{issue_number}: {issue_title[:60]}",
                    # The run's ID keeps a later plan for the same issue from colliding.
                    "path": f"docs/fix-plans/issue-{issue_number}-run-{run_id}.md",
                    "body": result.fix_plan,
                    "description": f"Adds a fix plan for #{issue_number} as a document. "
                    "It changes no code.",
                },
            )
        )
    actions = [ProposedAction(run_id=run_id, action_type=t, payload=p) for t, p in drafts]
    session.add_all(actions)
    logger.info("run %s drafted actions: %s", run_id, ", ".join(t for t, _ in drafts))
    return actions


def list_actions(session: Session, status: str | None = None, run_id: int | None = None):
    query = select(ProposedAction).order_by(ProposedAction.id)
    if status is not None:
        query = query.where(ProposedAction.status == status)
    if run_id is not None:
        query = query.where(ProposedAction.run_id == run_id)
    return list(session.scalars(query))


ALLOWED_MOVES = {
    "pending": {"approved", "rejected"},
    "approved": {"executing"},
    "executing": {"succeeded", "failed"},
    "rejected": set(),
    "succeeded": set(),
    "failed": set(),
}


class ActionNotFound(Exception):
    pass


class IssueChanged(Exception):
    """The draft answers a version of the issue that no longer exists."""


class ActionNotAllowed(Exception):
    """The repository isn't one we may change."""


def decide_action(
    session: Session, action_id: int, approve: bool, approver: str, note: str | None = None
) -> ProposedAction:
    """Approve or reject a pending action, record who did it, and commit."""
    action = session.get(ProposedAction, action_id)
    if action is None:
        raise ActionNotFound(f"proposed action {action_id} not found")
    move_action(
        session,
        action,
        "approved" if approve else "rejected",
        actor=approver,
        details={"note": note} if note else {},
        decided_by=approver,
        decided_at=now(),
    )
    session.commit()
    return action


def execute_action(
    session: Session, action_id: int, github: GitHubClient, writer: GitHubWriter, actor: str
) -> ProposedAction:
    """Carry out one approved action on GitHub. Returns it as succeeded or failed."""
    with log_work(f"action={action_id}"):
        return _execute_action(session, action_id, github, writer, actor)


def _execute_action(
    session: Session, action_id: int, github: GitHubClient, writer: GitHubWriter, actor: str
) -> ProposedAction:
    action = session.get(ProposedAction, action_id)
    if action is None:
        raise ActionNotFound(f"proposed action {action_id} not found")
    run = session.get_one(TriageRun, action.run_id)
    issue = session.get_one(Issue, run.issue_id)
    repository = session.get_one(Repository, issue.repository_id)
    repository_owner, repository_name = repository.owner, repository.name
    full_name = f"{repository_owner}/{repository_name}"
    # Two independent locks: the repository's own switch, and the one sandbox in our settings.
    if not repository.actions_allowed or full_name.lower() != writer.repository.lower():
        raise ActionNotAllowed(f"changes to {full_name} are not allowed")
    issue_number, action_type, payload = issue.number, action.action_type, action.payload
    seen = (run.issue_title, run.issue_body or "")

    session.rollback()  # Nothing to save yet, and no transaction stays open while we wait.
    latest = github.get_issue(repository_owner, repository_name, issue_number)
    if (latest.title, latest.body or "") != seen:
        raise IssueChanged(
            f"issue #{issue_number} was edited after the run read it; triage it again"
        )

    # Saved before calling GitHub, so a second request can't send it again, and a crash leaves
    # a trace. It also means no transaction is open while we wait.
    move_action(session, action, "executing", actor=actor)
    session.commit()
    try:
        if action_type == "add_labels":
            url = writer.add_labels(issue_number, payload["labels"])
        elif action_type == "post_reply":
            url = writer.post_reply(issue_number, payload["body"])
        else:
            url = writer.open_fix_plan_pr(branch=f"triage/fix-plan-{action_id}", **payload)
    except Exception as error:
        # Both outcomes are logged before they are saved, in case the database has just gone.
        logger.error("carrying out %s failed: %s", action_type, error_chain(error))
        move_action(session, action, "failed", actor="system", error=str(error)[:1_000])
        session.commit()
        if not isinstance(error, GitHubError):
            raise  # A bug in our code.
        return action
    logger.info("%s done on GitHub: %s", action_type, url)
    move_action(session, action, "succeeded", actor="system", result_url=url)
    session.commit()
    return action


def fail_interrupted_actions(session: Session) -> int:
    """Close actions left executing when the app stopped. Call once, at startup.

    Never retried: GitHub may already have made the change, so a person has to look. Like
    fail_abandoned_runs, this assumes one copy of the app.
    """
    actions = session.scalars(
        select(ProposedAction).where(ProposedAction.status == "executing")
    ).all()
    for action in actions:
        move_action(
            session,
            action,
            "failed",
            actor="system",
            error="interrupted: it may have happened, so check the issue on GitHub",
        )
    session.commit()
    if actions:
        logger.warning("marked %s interrupted actions as failed", len(actions))
    return len(actions)


def move_action(
    session: Session,
    action: ProposedAction,
    new_status: str,
    actor: str,
    details: dict[str, Any] | None = None,
    **changes,
) -> None:
    """Change an action's status with its audit event, in one transaction. Doesn't commit."""
    old_status = action.status
    if new_status not in ALLOWED_MOVES[old_status]:
        raise InvalidTransition(f"action {action.id} is {old_status}, so it cannot be {new_status}")
    moved_id = session.scalar(
        update(ProposedAction)
        .where(ProposedAction.id == action.id, ProposedAction.status == old_status)
        .values(status=new_status, **changes)
        .returning(ProposedAction.id)
        .execution_options(synchronize_session=False)
    )
    if moved_id is None:  # Someone else decided first.
        raise InvalidTransition(f"action {action.id} is no longer {old_status}")
    session.add(
        AuditEvent(
            run_id=action.run_id,
            action_id=action.id,
            actor=actor,
            event_type="action_status_changed",
            old_status=old_status,
            new_status=new_status,
            details=details or {},
        )
    )
    session.refresh(action)
    logger.info("action %s %s -> %s by %s", action.id, old_status, new_status, actor)


def list_audit_events(session: Session, run_id: int) -> list[AuditEvent]:
    return list(
        session.scalars(
            select(AuditEvent).where(AuditEvent.run_id == run_id).order_by(AuditEvent.id)
        )
    )
