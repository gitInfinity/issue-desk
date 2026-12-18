import subprocess

import pytest

from triage_agent.clients.git import GitError, update_checkout


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def source(tmp_path):
    """A small repository on disk, standing in for one on GitHub."""
    repo = tmp_path / "source"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    git("config", "user.email", "test@example.com", cwd=repo)
    git("config", "user.name", "Test", cwd=repo)
    (repo / "app.py").write_text("def due_by(day):\n    return day < 3\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "first", cwd=repo)
    return repo


def head(repo):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_first_call_clones_the_repository(tmp_path, source):
    checkout = update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())

    assert checkout.path == tmp_path / "checkouts" / "acme" / "taskpad"
    assert (checkout.path / "app.py").read_text().startswith("def due_by")
    assert checkout.commit_sha == head(source)


def test_later_call_brings_the_copy_up_to_date(tmp_path, source):
    update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())
    (source / "app.py").write_text("def due_by(day):\n    return day <= 3\n")
    git("commit", "-q", "-am", "fix", cwd=source)

    checkout = update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())

    assert "<= 3" in (checkout.path / "app.py").read_text()
    assert checkout.commit_sha == head(source)


def test_local_edits_in_the_copy_are_thrown_away(tmp_path, source):
    first = update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())
    (first.path / "app.py").write_text("tampered")

    checkout = update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())

    assert (checkout.path / "app.py").read_text().startswith("def due_by")


def test_missing_repository_raises_git_error(tmp_path):
    with pytest.raises(GitError, match="clone failed"):
        update_checkout(tmp_path / "checkouts", "acme", "nope", url=(tmp_path / "nope").as_uri())


@pytest.mark.parametrize(
    ("owner", "name"), [("..", "x"), ("acme", "a/b"), ("acme", "-upload-pack=x")]
)
def test_suspicious_names_are_refused(tmp_path, owner, name):
    with pytest.raises(ValueError):
        update_checkout(tmp_path / "checkouts", owner, name)


def test_clone_and_update_are_logged(tmp_path, source, caplog):
    caplog.set_level("INFO")
    update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())
    update_checkout(tmp_path / "checkouts", "acme", "taskpad", url=source.as_uri())

    assert "git clone acme/taskpad done" in caplog.text
    assert "git update acme/taskpad done" in caplog.text


def test_missing_git_is_a_clear_error(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr("triage_agent.clients.git.subprocess.run", no_git)

    with pytest.raises(GitError, match="clone failed: git could not be started"):
        update_checkout(tmp_path, "acme", "taskpad")
