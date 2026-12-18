import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from triage_agent.models import Repository

pytestmark = pytest.mark.integration


def test_new_repository_is_read_only_by_default(db):
    db.execute(insert(Repository).values(owner="encode", name="httpx"))

    row = db.execute(select(Repository.actions_allowed, Repository.created_at)).one()
    assert row.actions_allowed is False
    assert row.created_at.tzinfo is not None


def test_same_repository_in_different_case_is_rejected(db):
    db.execute(insert(Repository).values(owner="encode", name="httpx"))

    with pytest.raises(IntegrityError, match="uq_repositories_owner_name"):
        db.execute(insert(Repository).values(owner="Encode", name="HTTPX", actions_allowed=True))


def test_models_and_migrations_agree(migrated_database):
    # Raises if models.py was changed without creating a migration for it.
    command.check(Config(toml_file="pyproject.toml"))
