from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from triage_agent.models import Issue, Repository, RunStep, TriageRun

pytestmark = pytest.mark.integration


@pytest.fixture
def run_id(db):
    repository_id = db.execute(
        insert(Repository).values(owner="encode", name="httpx").returning(Repository.id)
    ).scalar_one()
    issue_id = db.execute(
        insert(Issue)
        .values(
            repository_id=repository_id,
            number=1,
            title="It crashes",
            state="open",
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        .returning(Issue.id)
    ).scalar_one()
    return db.execute(
        insert(TriageRun)
        .values(issue_id=issue_id, issue_title="It crashes")
        .returning(TriageRun.id)
    ).scalar_one()


def add_step(db, run_id=None, **changes):
    values = {
        "run_id": run_id,
        "sequence": 1,
        "kind": "tool_call",
        "name": "search_code",
        "input": {"query": "due_by"},
        "duration_ms": 12,
    }
    db.execute(insert(RunStep).values(values | changes))


def test_step_keeps_json_input_and_output(db, run_id):
    add_step(db, run_id, output={"matches": [{"path": "a.py", "line": 3}]})

    step = db.execute(select(RunStep.input, RunStep.output, RunStep.created_at)).one()
    assert step.input == {"query": "due_by"}
    assert step.output["matches"][0]["line"] == 3
    assert step.created_at.tzinfo is not None


def test_two_steps_cannot_share_a_sequence_number(db, run_id):
    add_step(db, run_id, sequence=1)

    with pytest.raises(IntegrityError, match="uq_run_steps_run_id_sequence"):
        add_step(db, run_id, sequence=1)


@pytest.mark.parametrize(
    ("values", "broken_rule"),
    [
        ({"kind": "shell_command"}, "ck_run_steps_kind"),
        ({"sequence": 0}, "ck_run_steps_sequence_positive"),
        ({"run_id": 999_999}, "fk_run_steps_run_id_triage_runs"),
    ],
)
def test_impossible_steps_are_rejected(db, run_id, values, broken_rule):
    with pytest.raises(IntegrityError, match=broken_rule):
        add_step(db, **({"run_id": run_id} | values))
