from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from triage_agent.models import Issue, ProposedAction, Repository, TriageRun

pytestmark = pytest.mark.integration


@pytest.fixture
def run_id(db):
    repository_id = db.execute(
        insert(Repository).values(owner="a", name="b").returning(Repository.id)
    ).scalar_one()
    issue_id = db.execute(
        insert(Issue)
        .values(
            repository_id=repository_id,
            number=1,
            title="t",
            state="open",
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        .returning(Issue.id)
    ).scalar_one()
    return db.execute(
        insert(TriageRun).values(issue_id=issue_id, issue_title="t").returning(TriageRun.id)
    ).scalar_one()


def add_action(db, **changes):
    values = {"action_type": "post_reply", "payload": {"body": "Thanks!"}}
    db.execute(insert(ProposedAction).values(values | changes))


def test_new_action_is_pending(db, run_id):
    add_action(db, run_id=run_id)

    assert db.execute(select(ProposedAction.status)).scalar_one() == "pending"


def test_one_action_of_each_type_per_run(db, run_id):
    add_action(db, run_id=run_id)

    with pytest.raises(IntegrityError, match="uq_proposed_actions_run_id_action_type"):
        add_action(db, run_id=run_id)


@pytest.mark.parametrize(
    ("changes", "broken_rule"),
    [
        ({"action_type": "merge_pull_request"}, "ck_proposed_actions_action_type"),
        (
            {"status": "done", "decided_by": "someone", "decided_at": datetime.now(UTC)},
            "ck_proposed_actions_status",
        ),
        ({"status": "approved"}, "ck_proposed_actions_decided_has_who_and_when"),
        ({"decided_by": "someone"}, "ck_proposed_actions_decided_has_who_and_when"),
    ],
)
def test_impossible_actions_are_rejected(db, run_id, changes, broken_rule):
    with pytest.raises(IntegrityError, match=broken_rule):
        add_action(db, **({"run_id": run_id} | changes))


def test_decided_action_records_who_and_when(db, run_id):
    add_action(
        db, run_id=run_id, status="approved", decided_by="maintainer", decided_at=datetime.now(UTC)
    )

    assert db.execute(select(ProposedAction.decided_by)).scalar_one() == "maintainer"
