"""Database configuration rules for marketplace settings."""

import logging

import pytest
from pydantic import SecretStr, ValidationError

from marketplace.core.config import DEFAULT_DATABASE_PORT, Settings
from tests.support import database_settings_kwargs, production_settings

_PASSWORD = "unique-secret-value"
_SPECIAL_PASSWORD = " p@ss:/?#[]% word "


def test_development_and_test_may_omit_database_settings() -> None:
    for environment in ("development", "test"):
        settings = Settings(environment=environment, _env_file=None)

        assert settings.database_configured is False
        assert settings.db_host is None
        assert settings.db_port is None
        assert settings.db_name is None
        assert settings.db_user is None
        assert settings.db_password is None
        assert settings.effective_db_port is None


def test_production_requires_database_settings() -> None:
    with pytest.raises(
        ValidationError,
        match="production requires complete database configuration",
    ):
        Settings(environment="production", _env_file=None)


def test_complete_database_settings_are_accepted() -> None:
    settings = Settings(
        **database_settings_kwargs(db_port=5433, db_password=_SPECIAL_PASSWORD),
        _env_file=None,
    )

    assert settings.database_configured is True
    assert settings.db_host == "db.example"
    assert settings.db_port == 5433
    assert settings.db_name == "marketplace"
    assert settings.db_user == "marketplace_app"
    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert settings.effective_db_port == 5433


def test_omitted_port_defaults_when_configuration_is_complete() -> None:
    settings = Settings(**database_settings_kwargs(), _env_file=None)

    assert settings.db_port is None
    assert settings.effective_db_port == DEFAULT_DATABASE_PORT


@pytest.mark.parametrize(
    "overrides",
    [
        {"db_host": "db.example"},
        {"db_name": "marketplace"},
        {"db_user": "marketplace_app"},
        {"db_password": SecretStr(_PASSWORD)},
        {"db_host": "db.example", "db_name": "marketplace", "db_port": 5432},
        {
            "db_host": "db.example",
            "db_name": "marketplace",
            "db_user": "marketplace_app",
        },
    ],
)
def test_partial_database_configuration_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(
        ValidationError,
        match="when any database setting is provided",
    ):
        Settings(**overrides, _env_file=None)


def test_port_only_configuration_is_rejected() -> None:
    with pytest.raises(
        ValidationError,
        match="when any database setting is provided",
    ):
        Settings(db_port=5432, _env_file=None)


def test_production_partial_configuration_reports_production_requirement() -> None:
    with pytest.raises(
        ValidationError,
        match="production requires complete database configuration",
    ):
        Settings(
            environment="production",
            db_host="db.example",
            db_port=5432,
            _env_file=None,
        )


@pytest.mark.parametrize("port", [1, 65535])
def test_port_boundaries_are_accepted(port: int) -> None:
    settings = Settings(**database_settings_kwargs(db_port=port), _env_file=None)

    assert settings.effective_db_port == port


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_port_outside_range_is_rejected(port: int) -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(**database_settings_kwargs(db_port=port), _env_file=None)

    assert any(error["loc"] == ("db_port",) for error in exc_info.value.errors())
    assert "test-password" not in str(exc_info.value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("db_host", ""),
        ("db_host", "   "),
        ("db_host", "\x00"),
        ("db_host", "db\x00"),
        ("db_name", ""),
        ("db_name", "\t"),
        ("db_name", "market\x00place"),
        ("db_user", ""),
        ("db_user", " "),
        ("db_user", "app\x00"),
    ],
)
def test_invalid_database_text_is_rejected(field: str, value: str) -> None:
    overrides = database_settings_kwargs()
    overrides[field] = value

    with pytest.raises(ValidationError) as exc_info:
        Settings(**overrides, _env_file=None)

    assert any(error["loc"] == (field,) for error in exc_info.value.errors())
    if any(not character.isspace() and character != "\x00" for character in value):
        assert value not in str(exc_info.value)


@pytest.mark.parametrize("password", ["", "   ", "\n\t", "secret\x00"])
def test_invalid_database_password_is_rejected(password: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            **database_settings_kwargs(db_password=password),
            _env_file=None,
        )

    text = str(exc_info.value)
    if password.strip() or "\x00" in password:
        assert password not in text
    assert any(error["loc"] == ("db_password",) for error in exc_info.value.errors())


def test_password_whitespace_and_special_characters_are_preserved() -> None:
    settings = Settings(
        **database_settings_kwargs(db_password=_SPECIAL_PASSWORD),
        _env_file=None,
    )

    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == _SPECIAL_PASSWORD


def test_environment_and_dotenv_precedence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "MARKETPLACE_DB_HOST=from-dotenv",
                "MARKETPLACE_DB_NAME=from-dotenv",
                "MARKETPLACE_DB_USER=from-dotenv",
                "MARKETPLACE_DB_PASSWORD=from-dotenv",
                "MARKETPLACE_DB_PORT=5432",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_PASSWORD", _SPECIAL_PASSWORD)

    from_sources = Settings(_env_file=env_file)
    from_constructor = Settings(
        db_host="from-constructor",
        _env_file=env_file,
    )

    assert from_sources.db_host == "from-env"
    assert from_sources.db_name == "from-dotenv"
    assert from_sources.db_user == "from-dotenv"
    assert from_sources.db_port == 5432
    assert from_sources.db_password is not None
    assert from_sources.db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert from_constructor.db_host == "from-constructor"
    assert from_constructor.db_password is not None
    assert from_constructor.db_password.get_secret_value() == _SPECIAL_PASSWORD


def test_dotenv_password_quoting_preserves_special_characters(tmp_path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "\n".join(
            [
                "MARKETPLACE_DB_HOST=db.example",
                "MARKETPLACE_DB_NAME=marketplace",
                "MARKETPLACE_DB_USER=marketplace_app",
                'MARKETPLACE_DB_PASSWORD=" p@ss:/?#[]% word "',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert settings.effective_db_port == DEFAULT_DATABASE_PORT


def test_database_environment_names_are_case_insensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("marketplace_db_host", "db.example")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("Marketplace_Db_User", "marketplace_app")
    monkeypatch.setenv("marketplace_db_password", _PASSWORD)

    settings = Settings(_env_file=None)

    assert settings.database_configured is True
    assert settings.db_user == "marketplace_app"
    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == _PASSWORD


def test_database_settings_remain_immutable() -> None:
    settings = Settings(**database_settings_kwargs(), _env_file=None)

    with pytest.raises(ValidationError):
        settings.db_host = "other.example"
    with pytest.raises(ValidationError):
        settings.db_password = SecretStr("other-password")


def test_credentials_are_hidden_from_ordinary_representations() -> None:
    settings = production_settings(db_password=_PASSWORD)

    assert _PASSWORD not in repr(settings)
    assert _PASSWORD not in str(settings)
    assert _PASSWORD not in settings.model_dump_json()
    assert _PASSWORD not in repr(settings.model_dump())
    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == _PASSWORD


def test_validation_errors_do_not_print_the_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                **database_settings_kwargs(db_password=f"{_PASSWORD}\x00"),
                _env_file=None,
            )

    assert _PASSWORD not in str(exc_info.value)
    assert _PASSWORD not in caplog.text


def test_invalid_port_from_the_environment_hides_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "db.example")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_DB_USER", "marketplace_app")
    monkeypatch.setenv("MARKETPLACE_DB_PASSWORD", _PASSWORD)
    monkeypatch.setenv("MARKETPLACE_DB_PORT", "not-a-port")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    text = str(exc_info.value)
    assert _PASSWORD not in text
    assert "not-a-port" not in text
    assert any(error["loc"] == ("db_port",) for error in exc_info.value.errors())


def test_postgres_bootstrap_keys_in_the_application_dotenv_are_rejected(tmp_path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "MARKETPLACE_ENVIRONMENT=development\nPOSTGRES_PASSWORD=secret\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=env_file)

    assert any(error["type"] == "extra_forbidden" for error in exc_info.value.errors())


def test_production_debug_is_still_rejected_with_complete_database_settings() -> None:
    with pytest.raises(
        ValidationError,
        match="debug must be false when environment is production",
    ):
        production_settings(debug=True)
