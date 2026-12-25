import io
import logging
import os
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

# Runs before any test imports the app, so your own .env can't change test results
# and tests can never touch your development database.
SERVER = "postgresql+psycopg://triage:local-only@127.0.0.1:5433"
os.environ["LOG_LEVEL"] = "INFO"
os.environ["DATABASE_URL"] = f"{SERVER}/triage_test"
for name in (
    "GITHUB_TOKEN",
    "OPENROUTER_API_KEY",
    "LLM_MODELS",
    "MAX_LLM_CALLS",
    "LLM_SECONDS_BETWEEN_CALLS",
    "APPROVAL_KEY",
    "APPROVER_NAME",
    "SANDBOX_REPOSITORY",
    "SANDBOX_GITHUB_TOKEN",
):
    os.environ.pop(name, None)  # Tests never use real keys or a model you chose.

from triage_agent.core.config import Settings  # noqa: E402

Settings.model_config["env_file"] = None  # The app would read your keys from .env as well.

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from triage_agent.api.dependencies import get_session_factory  # noqa: E402
from triage_agent.clients.github import (  # noqa: E402
    GitHubCommit,
    GitHubCommitSummary,
    GitHubFileChange,
)
from triage_agent.core.logging_config import build_handler  # noqa: E402
from triage_agent.main import app  # noqa: E402


@pytest.fixture(scope="session")
def migrated_database():
    """Build an empty test database by running the real migrations, once per test run."""
    admin = create_engine(f"{SERVER}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS triage_test WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE triage_test"))
    command.upgrade(Config(toml_file="pyproject.toml"), "head")


@pytest.fixture
def db(migrated_database):
    """A connection whose changes are undone after each test."""
    with app.state.engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def client(db, monkeypatch):
    """Calls the API. Endpoints share the test's connection, so they see its unsaved rows."""

    def new_session():
        return Session(db, join_transaction_mode="create_savepoint")

    monkeypatch.setitem(app.dependency_overrides, get_session_factory, lambda: new_session)
    return TestClient(app)


@pytest.fixture
def session(db):
    """An ORM session on the test's connection, for testing services directly."""
    with Session(db, join_transaction_mode="create_savepoint") as session:
        yield session


@pytest.fixture
def app_state():
    """Change app.state values for one test, then put the old ones back.

    Not monkeypatch.setattr: app.state keeps its values outside __dict__, so pytest would
    delete them afterwards instead of restoring them.
    """
    saved = {}

    def set_value(name, value):
        saved.setdefault(name, getattr(app.state, name))
        setattr(app.state, name, value)

    yield set_value
    for name, value in saved.items():
        setattr(app.state, name, value)


@pytest.fixture
def read_logs():
    """Capture our log lines as they would be printed."""
    stream = io.StringIO()
    handler = build_handler(stream)
    logging.getLogger().addHandler(handler)
    yield lambda: [line for line in stream.getvalue().splitlines() if "] triage_agent" in line]
    logging.getLogger().removeHandler(handler)


class LocalGitHub:
    """Answers the agent's questions about commits from a local repository, not the network."""

    def __init__(self, path):
        self.path = path

    def git(self, *args):
        command = ["git", "-c", "core.safecrlf=false", *args]
        return subprocess.run(
            command, cwd=self.path, capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout

    def list_recent_commits(self, owner, name, limit=10):
        lines = self.git("log", f"-{limit}", "--format=%H%x09%cI%x09%s").splitlines()
        rows = [line.split("\t") for line in lines]
        return [GitHubCommitSummary(sha=s, date=d, message=m) for s, d, m in rows]

    def get_commit(self, owner, name, sha):
        [summary] = [c for c in self.list_recent_commits(owner, name, 100) if c.sha.startswith(sha)]
        files = []
        for line in self.git("show", "--numstat", "--format=", sha).splitlines():
            added, deleted, filename = line.split("\t")
            files.append(
                GitHubFileChange(
                    filename=filename,
                    status="modified",
                    additions=added,
                    deletions=deleted,
                    patch=self.git("show", "--format=", sha, "--", filename),
                )
            )
        return GitHubCommit(**summary.model_dump(), files=files)


@pytest.fixture(scope="session")
def taskpad(tmp_path_factory):
    """The sandbox project, built as a real Git repository."""
    script = Path(__file__).parent.parent / "sandbox" / "build.py"
    build = runpy.run_path(str(script))["build"]
    path = tmp_path_factory.mktemp("sandbox") / "taskpad"
    build(path)
    return SimpleNamespace(path=path, github=LocalGitHub(path), build=build)
