import pytest
from pydantic import ValidationError

from triage_agent.core.config import Settings


def test_log_level_defaults_to_info(monkeypatch):
    monkeypatch.delenv("LOG_LEVEL")

    assert Settings(_env_file=None).log_level == "INFO"


def test_environment_variable_wins_over_env_file(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LOG_LEVEL=ERROR")

    monkeypatch.delenv("LOG_LEVEL")
    assert Settings(_env_file=env_file).log_level == "ERROR"

    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert Settings(_env_file=env_file).log_level == "DEBUG"


def test_invalid_value_is_rejected_without_being_printed(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "my-secret")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "log_level" in str(error.value)
    assert "my-secret" not in str(error.value)


def test_misspelled_name_in_env_file_is_rejected(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LOG_LEVLE=DEBUG")

    with pytest.raises(ValidationError, match="(?i)log_levle"):
        Settings(_env_file=env_file)


def test_missing_database_url_is_rejected(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")

    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)


def test_database_password_is_hidden_when_settings_are_printed():
    assert "local-only" not in repr(Settings(_env_file=None))


def test_github_token_is_optional_and_hidden_when_printed(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert Settings(_env_file=None).github_token is None

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_example")
    settings = Settings(_env_file=None)
    assert settings.github_token.get_secret_value() == "ghp_example"
    assert "ghp_example" not in repr(settings)


def test_llm_key_is_optional_and_hidden_and_models_have_a_default(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODELS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.openrouter_api_key is None
    assert len(settings.llm_models) >= 5
    assert all(model.endswith(":free") for model in settings.llm_models)

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-example")
    assert "sk-or-example" not in repr(Settings(_env_file=None))


def test_llm_models_can_be_chosen_but_not_left_empty(monkeypatch):
    monkeypatch.setenv("LLM_MODELS", '["a:free", "b:free"]')
    assert Settings(_env_file=None).llm_models == ["a:free", "b:free"]

    monkeypatch.setenv("LLM_MODELS", "[]")
    with pytest.raises(ValidationError, match="llm_models"):
        Settings(_env_file=None)


@pytest.mark.parametrize("only", ["SANDBOX_REPOSITORY", "SANDBOX_GITHUB_TOKEN"])
def test_sandbox_settings_must_be_set_together(monkeypatch, only):
    monkeypatch.setenv(only, "acme/taskpad")

    with pytest.raises(ValidationError, match="set both SANDBOX_REPOSITORY"):
        Settings(_env_file=None)


def test_sandbox_token_is_hidden_when_printed(monkeypatch):
    monkeypatch.setenv("SANDBOX_REPOSITORY", "acme/taskpad")
    monkeypatch.setenv("SANDBOX_GITHUB_TOKEN", "write-token-example")

    assert "write-token-example" not in repr(Settings(_env_file=None))


@pytest.mark.parametrize("value", ["0", "21", "many"])
def test_llm_call_limit_must_be_sensible(monkeypatch, value):
    monkeypatch.setenv("MAX_LLM_CALLS", value)

    with pytest.raises(ValidationError, match="max_llm_calls"):
        Settings(_env_file=None)


def test_llm_call_limit_is_eight_unless_changed(monkeypatch):
    assert Settings(_env_file=None).max_llm_calls == 8
    monkeypatch.setenv("MAX_LLM_CALLS", "3")
    assert Settings(_env_file=None).max_llm_calls == 3


@pytest.mark.parametrize("value", ["-1", "61", "nan"])
def test_pause_between_llm_calls_must_be_sensible(monkeypatch, value):
    monkeypatch.setenv("LLM_SECONDS_BETWEEN_CALLS", value)

    with pytest.raises(ValidationError, match="llm_seconds_between_calls"):
        Settings(_env_file=None)
