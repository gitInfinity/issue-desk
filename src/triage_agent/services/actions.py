"""Turns a finished triage into proposed actions. Drafting only: nothing here talks to GitHub."""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from triage_agent.agent.result import TriageResult
from triage_agent.models import ProposedAction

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
                    "path": f"docs/fix-plans/issue-{issue_number}.md",
                    "body": result.fix_plan,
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
