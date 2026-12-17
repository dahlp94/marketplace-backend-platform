"""Tests for typed marketplace settings."""

import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from marketplace.core.config import Settings
from tests.support import database_settings_kwargs, production_database_env

_TRUE_VALUES = ("true", "1", "yes", "on", "y", "t")
_FALSE_VALUES = ("false", "0", "no", "off", "n", "f")


def test_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment == "development"
    assert settings.debug is False


@pytest.mark.parametrize("environment", ["development", "test", "production"])
def test_accepted_environments(environment: str) -> None:
    kwargs: dict[str, object] = {"environment": environment, "_env_file": None}
    if environment == "production":
        kwargs.update(database_settings_kwargs())

    settings = Settings(**kwargs)

    assert settings.environment == environment


@pytest.mark.parametrize("environment", ["staging", "prod", "PRODUCTION"])
def test_invalid_environment_is_rejected(environment: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment=environment, _env_file=None)


@pytest.mark.parametrize(
    ("variable", "value", "expected"),
    [
        ("MARKETPLACE_ENVIRONMENT", "test", "test"),
        ("marketplace_environment", "production", "production"),
    ],
)
def test_prefixed_environment_variable_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str,
    expected: str,
) -> None:
    monkeypatch.setenv(variable, value)
    if expected == "production":
        for name, env_value in production_database_env().items():
            monkeypatch.setenv(name, env_value)

    settings = Settings(_env_file=None)

    assert settings.environment == expected


def test_operating_system_variables_outside_the_model_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("MARKETPLACE_NOT_A_FIELD", "value")

    settings = Settings(_env_file=None)

    assert settings.environment == "development"
    assert settings.debug is False


@pytest.mark.parametrize("value", _TRUE_VALUES)
def test_boolean_environment_strings_are_true(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DEBUG", value)

    assert Settings(_env_file=None).debug is True


@pytest.mark.parametrize("value", _FALSE_VALUES)
def test_boolean_environment_strings_are_false(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    value: str,
) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("MARKETPLACE_DEBUG=true\n", encoding="utf-8")
    monkeypatch.setenv("MARKETPLACE_DEBUG", value)

    assert Settings(_env_file=env_file).debug is False


@pytest.mark.parametrize("value", ["maybe", "2"])
def test_invalid_boolean_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DEBUG", value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_production_debug_is_rejected() -> None:
    with pytest.raises(
        ValidationError,
        match="debug must be false when environment is production",
    ):
        Settings(environment="production", debug=True, _env_file=None)


def test_production_debug_environment_variables_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "production")
    monkeypatch.setenv("MARKETPLACE_DEBUG", "true")

    with pytest.raises(
        ValidationError,
        match="debug must be false when environment is production",
    ):
        Settings(_env_file=None)


def test_dotenv_file_is_loaded(tmp_path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "MARKETPLACE_ENVIRONMENT=test\nMARKETPLACE_DEBUG=true\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.environment == "test"
    assert settings.debug is True


def test_environment_variables_override_dotenv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MARKETPLACE_ENVIRONMENT=development\nMARKETPLACE_DEBUG=false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "test")

    settings = Settings(_env_file=env_file)

    assert settings.environment == "test"
    assert settings.debug is False


def test_constructor_overrides_environment_and_dotenv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MARKETPLACE_ENVIRONMENT=test\nMARKETPLACE_DEBUG=false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "production")
    monkeypatch.setenv("MARKETPLACE_DEBUG", "false")

    settings = Settings(environment="development", debug=True, _env_file=env_file)

    assert settings.environment == "development"
    assert settings.debug is True


def test_missing_dotenv_file_uses_defaults(tmp_path) -> None:
    assert not (tmp_path / ".env").exists()

    settings = Settings()

    assert settings.environment == "development"
    assert settings.debug is False


def test_env_file_none_disables_dotenv(tmp_path) -> None:
    (tmp_path / ".env").write_text(
        "MARKETPLACE_ENVIRONMENT=production\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=None)

    assert settings.environment == "development"


@pytest.mark.parametrize(
    "contents",
    [
        "MARKETPLACE_ENVIRONMENT=development\nMARKETPLACE_UNKNOWN=value\n",
        "MARKETPLACE_ENVIRONMENT=development\nUNRELATED=value\n",
    ],
)
def test_unknown_dotenv_key_is_rejected(tmp_path, contents: str) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(contents, encoding="utf-8")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=env_file)

    assert any(error["type"] == "extra_forbidden" for error in exc_info.value.errors())


def test_empty_environment_assignment_is_rejected(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("MARKETPLACE_ENVIRONMENT=\n", encoding="utf-8")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=env_file)

    assert any(
        error["loc"] == ("environment",) and error["type"] == "literal_error"
        for error in exc_info.value.errors()
    )


def test_empty_debug_assignment_is_rejected(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("MARKETPLACE_DEBUG=\n", encoding="utf-8")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=env_file)

    assert any(
        error["loc"] == ("debug",) and error["type"] == "bool_parsing"
        for error in exc_info.value.errors()
    )


def test_settings_loads_default_dotenv_from_working_directory(tmp_path: Path) -> None:
    assert Path.cwd() == tmp_path
    (tmp_path / ".env").write_text(
        "MARKETPLACE_ENVIRONMENT=test\nMARKETPLACE_DEBUG=true\n",
        encoding="utf-8",
    )

    settings = Settings()

    assert settings.environment == "test"
    assert settings.debug is True


@pytest.mark.parametrize(
    "contents",
    [
        "MARKETPLACE_ENVIRONMENT\n",
        "MARKETPLACE_UNKNOWN\n",
    ],
)
def test_bare_dotenv_key_is_not_applied(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    contents: str,
) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(contents, encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        settings = Settings(_env_file=env_file)

    assert settings.environment == "development"
    assert settings.debug is False
    assert [record for record in caplog.records if record.name == "dotenv.main"] == []


def test_empty_unknown_dotenv_assignment_is_not_applied(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("MARKETPLACE_UNKNOWN=\n", encoding="utf-8")

    settings = Settings(_env_file=env_file)

    assert settings.environment == "development"
    assert settings.debug is False


@pytest.mark.parametrize(
    "contents",
    [
        "MARKETPLACE_ENVIRONMENT production\n",
        'MARKETPLACE_ENVIRONMENT="production\n',
    ],
)
def test_malformed_dotenv_statement_is_ignored(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    contents: str,
) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(contents, encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        settings = Settings(_env_file=env_file)

    assert settings.environment == "development"
    assert settings.debug is False
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == "dotenv.main"
    ] == ["python-dotenv could not parse statement starting at line 1"]


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [("development", True), ("test", True), ("production", False)],
)
def test_docs_enabled_follows_environment(environment: str, enabled: bool) -> None:
    kwargs: dict[str, object] = {"environment": environment, "_env_file": None}
    if environment == "production":
        kwargs.update(database_settings_kwargs())

    settings = Settings(**kwargs)

    assert settings.docs_enabled is enabled


def test_settings_are_immutable() -> None:
    settings = Settings(_env_file=None)

    with pytest.raises(ValidationError):
        settings.environment = "production"
