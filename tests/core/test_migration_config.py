"""Migration settings, URL construction, and the migration engine."""

import logging
import subprocess
import traceback
from pathlib import Path

import psycopg
import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import SettingsError
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from marketplace.core.config import DEFAULT_DATABASE_PORT, Settings
from marketplace.core.database import CONNECT_TIMEOUT_SECONDS, DRIVER_NAME
from marketplace.core.migration_config import (
    MigrationSettings,
    build_migration_url,
    build_offline_database_url,
    create_migration_engine,
)
from marketplace.core.migration_config import create_engine as sqlalchemy_create_engine

_PASSWORD = "migration-secret-value"
_SPECIAL_PASSWORD = " p@ss:/?#[]% word "
_DIAGNOSTIC_PASSWORD = "synth-migration-password-xyz"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFINED_INTERPOLATION = "from-env-value"


def _migration_kwargs(**overrides: object) -> dict[str, object]:
    password = overrides.pop("migration_db_password", _PASSWORD)
    values: dict[str, object] = {
        "db_host": "db.example",
        "db_name": "marketplace",
        "migration_db_user": "marketplace_migrator",
        "migration_db_password": (
            password if isinstance(password, SecretStr) else SecretStr(str(password))
        ),
        "_env_file": None,
    }
    values.update(overrides)
    return values


def _write_location_env(directory: Path, host: str = "from-app") -> None:
    (directory / ".env").write_text(
        "\n".join(
            [
                "MARKETPLACE_ENVIRONMENT=development",
                f"MARKETPLACE_DB_HOST={host}",
                "MARKETPLACE_DB_PORT=5432",
                "MARKETPLACE_DB_NAME=marketplace",
                "MARKETPLACE_DB_USER=marketplace_app",
                "MARKETPLACE_DB_PASSWORD=app-secret-value",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def _write_migration_env(
    directory: Path,
    *,
    host: str | None = None,
    password: str = _PASSWORD,
) -> None:
    lines = [
        "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
        f"MARKETPLACE_MIGRATION_DB_PASSWORD={password}",
    ]
    if host is not None:
        lines.insert(0, f"MARKETPLACE_DB_HOST={host}")
    (directory / ".env.migration").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_constructor_accepts_a_complete_migration_configuration() -> None:
    settings = MigrationSettings(**_migration_kwargs(db_port=5433))

    assert settings.db_host == "db.example"
    assert settings.db_port == 5433
    assert settings.db_name == "marketplace"
    assert settings.migration_db_user == "marketplace_migrator"
    assert settings.migration_db_password.get_secret_value() == _PASSWORD
    assert settings.effective_db_port == 5433


def test_omitted_port_defaults_to_the_application_port() -> None:
    settings = MigrationSettings(**_migration_kwargs())

    assert settings.db_port is None
    assert settings.effective_db_port == DEFAULT_DATABASE_PORT


@pytest.mark.parametrize(
    "variable",
    [
        "MARKETPLACE_MIGRATION_DB_USER",
        "marketplace_migration_db_user",
    ],
)
def test_environment_variables_are_loaded(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv(variable, "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", _SPECIAL_PASSWORD)

    settings = MigrationSettings(_env_file=None)

    assert settings.db_host == "from-env"
    assert settings.migration_db_user == "marketplace_migrator"
    assert settings.migration_db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert settings.effective_db_port == DEFAULT_DATABASE_PORT


def test_application_credentials_are_not_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MARKETPLACE_DB_USER", raising=False)
    monkeypatch.delenv("MARKETPLACE_DB_PASSWORD", raising=False)

    settings = MigrationSettings(**_migration_kwargs())

    assert not hasattr(settings, "db_user")
    assert not hasattr(settings, "db_password")
    assert settings.migration_db_user == "marketplace_migrator"


@pytest.mark.parametrize(
    "missing",
    ["db_host", "db_name", "migration_db_user", "migration_db_password"],
)
def test_missing_credentials_are_rejected(missing: str) -> None:
    values = _migration_kwargs()
    values.pop(missing)

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**values)

    assert _PASSWORD not in str(exc_info.value)
    assert any(error["loc"] == (missing,) for error in exc_info.value.errors())


def test_partial_configuration_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(migration_db_user="marketplace_migrator", _env_file=None)

    assert _PASSWORD not in str(exc_info.value)
    assert any(error["type"] == "missing" for error in exc_info.value.errors())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("db_host", ""),
        ("db_host", "   "),
        ("db_host", "db\x00"),
        ("db_name", "\t"),
        ("db_name", "market\x00place"),
        ("migration_db_user", ""),
        ("migration_db_user", " "),
        ("migration_db_user", "role\x00"),
    ],
)
def test_blank_or_nul_text_is_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_migration_kwargs(**{field: value}))

    assert any(error["loc"] == (field,) for error in exc_info.value.errors())
    if any(not character.isspace() and character != "\x00" for character in value):
        assert value not in str(exc_info.value)


@pytest.mark.parametrize("password", ["", "   ", "\n\t", f"{_PASSWORD}\x00"])
def test_blank_or_nul_password_is_rejected(password: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_migration_kwargs(migration_db_password=password))

    text = str(exc_info.value)
    if password.strip("\n\t ") or "\x00" in password:
        assert password not in text
        assert _PASSWORD not in text
    assert any(
        error["loc"] == ("migration_db_password",) for error in exc_info.value.errors()
    )


@pytest.mark.parametrize("port", [0, -1, 65536, "not-a-port"])
def test_invalid_port_is_rejected(port: object) -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_migration_kwargs(db_port=port))

    assert _PASSWORD not in str(exc_info.value)
    assert any(error["loc"] == ("db_port",) for error in exc_info.value.errors())


def test_invalid_port_from_the_environment_hides_the_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "db.example")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", _SPECIAL_PASSWORD)
    monkeypatch.setenv("MARKETPLACE_DB_PORT", "not-a-port")

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(_env_file=None)

    assert _SPECIAL_PASSWORD not in str(exc_info.value)


def test_special_character_password_is_preserved_in_the_url() -> None:
    settings = MigrationSettings(
        **_migration_kwargs(migration_db_password=_SPECIAL_PASSWORD, db_port=5433)
    )
    url = build_migration_url(settings)

    assert isinstance(url, URL)
    assert url.drivername == DRIVER_NAME
    assert url.username == "marketplace_migrator"
    assert url.password == _SPECIAL_PASSWORD
    assert url.host == "db.example"
    assert url.port == 5433
    assert url.database == "marketplace"
    rendered = str(url)
    assert rendered == url.render_as_string(hide_password=True)
    assert _SPECIAL_PASSWORD not in rendered
    assert _SPECIAL_PASSWORD not in repr(url)
    assert "***" in rendered
    assert "%25" not in rendered


def test_omitted_port_is_applied_in_the_url() -> None:
    url = build_migration_url(MigrationSettings(**_migration_kwargs()))

    assert url.port == DEFAULT_DATABASE_PORT
    assert _PASSWORD not in str(url)


def test_offline_url_has_no_credentials() -> None:
    url = build_offline_database_url()

    assert url.drivername == DRIVER_NAME
    assert url.username is None
    assert url.password is None
    assert url.host is None
    assert url.port is None
    assert url.database is None
    assert str(url) == "postgresql+psycopg://"


def test_representations_hide_the_password() -> None:
    settings = MigrationSettings(
        **_migration_kwargs(migration_db_password=_SPECIAL_PASSWORD)
    )

    assert _SPECIAL_PASSWORD not in repr(settings)
    assert _SPECIAL_PASSWORD not in str(settings)
    assert _SPECIAL_PASSWORD not in settings.model_dump_json()
    assert _SPECIAL_PASSWORD not in repr(settings.model_dump())
    assert settings.migration_db_password.get_secret_value() == _SPECIAL_PASSWORD


def test_validation_errors_and_logs_hide_the_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(
                **_migration_kwargs(migration_db_password=f"{_PASSWORD}\x00")
            )

    assert _PASSWORD not in str(exc_info.value)
    assert _PASSWORD not in caplog.text


def test_settings_are_frozen() -> None:
    settings = MigrationSettings(**_migration_kwargs())

    with pytest.raises(ValidationError):
        settings.db_host = "other.example"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        settings.migration_db_password = SecretStr("other-password")  # type: ignore[misc]


def test_constructor_rejects_the_application_user_field() -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_migration_kwargs(db_user="marketplace_app"))

    assert any(error["type"] == "extra_forbidden" for error in exc_info.value.errors())
    assert _PASSWORD not in str(exc_info.value)


def test_location_is_reused_from_the_application_dotenv(tmp_path: Path) -> None:
    _write_location_env(tmp_path)
    _write_migration_env(tmp_path, password=f'"{_SPECIAL_PASSWORD}"')

    settings = MigrationSettings()

    assert settings.db_host == "from-app"
    assert settings.db_name == "marketplace"
    assert settings.db_port == 5432
    assert settings.migration_db_user == "marketplace_migrator"
    assert settings.migration_db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert "app-secret-value" not in repr(settings)
    assert _SPECIAL_PASSWORD not in repr(settings)


def test_migration_file_overrides_the_application_host(tmp_path: Path) -> None:
    _write_location_env(tmp_path, host="from-app")
    _write_migration_env(tmp_path, host="from-migration")

    settings = MigrationSettings()

    assert settings.db_host == "from-migration"
    assert "app-secret-value" not in repr(settings)


def test_environment_overrides_dotenv_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_location_env(tmp_path, host="from-app")
    _write_migration_env(tmp_path, host="from-migration", password="from-file")
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", _SPECIAL_PASSWORD)

    settings = MigrationSettings()

    assert settings.db_host == "from-env"
    assert settings.migration_db_password.get_secret_value() == _SPECIAL_PASSWORD
    assert "from-file" not in repr(settings)


def test_constructor_overrides_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "from-env")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "from-env")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", "from-env")

    settings = MigrationSettings(
        **_migration_kwargs(db_host="from-constructor"),
    )

    assert settings.db_host == "from-constructor"
    assert settings.migration_db_password.get_secret_value() == _PASSWORD


def test_env_file_none_skips_dotenv_files(tmp_path: Path) -> None:
    _write_location_env(tmp_path)
    _write_migration_env(tmp_path)

    with pytest.raises(ValidationError):
        MigrationSettings(_env_file=None)


def test_unrecognized_migration_file_key_hides_the_value(tmp_path: Path) -> None:
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_DB_HOST=db.example",
                "MARKETPLACE_DB_NAME=marketplace",
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                f"MARKETPLACE_MIGRATION_DB_PASSWORD={_PASSWORD}",
                "MARKETPLACE_DB_USER=marketplace_app",
                "MARKETPLACE_DB_PASSWORD=leaked-secret",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SettingsError, match="unrecognized migration setting") as exc_info:
        MigrationSettings()

    text = str(exc_info.value)
    assert "leaked-secret" not in text
    assert _PASSWORD not in text
    assert "MARKETPLACE_DB_USER" in text
    assert "MARKETPLACE_DB_PASSWORD" in text


def test_empty_unknown_migration_key_is_ignored(tmp_path: Path) -> None:
    _write_location_env(tmp_path)
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_NOT_A_FIELD=",
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                f"MARKETPLACE_MIGRATION_DB_PASSWORD={_PASSWORD}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = MigrationSettings()

    assert settings.db_host == "from-app"
    assert settings.migration_db_password.get_secret_value() == _PASSWORD


def test_migration_engine_uses_null_pool_and_does_not_connect(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    captured: dict[str, object] = {}

    def spy(url: URL, **kwargs: object):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return sqlalchemy_create_engine(url, **kwargs)

    def fail_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("migration engine construction opened a connection")

    monkeypatch.setattr("marketplace.core.migration_config.create_engine", spy)
    monkeypatch.setattr(psycopg, "connect", fail_connect)
    settings = MigrationSettings(
        **_migration_kwargs(migration_db_password=_SPECIAL_PASSWORD)
    )

    with caplog.at_level(logging.DEBUG):
        engine = create_migration_engine(settings)

    kwargs = captured["kwargs"]
    url = captured["url"]
    assert isinstance(url, URL)
    assert isinstance(kwargs, dict)
    assert kwargs["poolclass"] is NullPool
    assert kwargs["connect_args"] == {
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
        "options": "-csearch_path=public",
    }
    assert kwargs["echo"] is False
    assert kwargs["hide_parameters"] is True
    assert "pool_size" not in kwargs
    assert isinstance(engine.pool, NullPool)
    assert engine.echo is False
    assert engine.hide_parameters is True
    assert _SPECIAL_PASSWORD not in str(engine)
    assert _SPECIAL_PASSWORD not in caplog.text
    engine.dispose()


def test_application_startup_does_not_need_migration_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from marketplace.main import create_app

    def fail_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("application startup opened a connection")

    monkeypatch.setattr(psycopg, "connect", fail_connect)
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "   ")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", "")
    settings = Settings(environment="test", _env_file=None)

    application = create_app(settings)
    with TestClient(application) as client:
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.json() == {
        "service": "marketplace-backend-platform",
        "api_version": "v1",
    }
    with pytest.raises(ValidationError):
        MigrationSettings(_env_file=None)


def test_application_dotenv_rejects_migration_credentials(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                f"MARKETPLACE_MIGRATION_DB_PASSWORD={_PASSWORD}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError) as exc_info:
        Settings()

    assert _PASSWORD not in str(exc_info.value)


def test_invalid_migration_file_does_not_block_application_startup(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from marketplace.main import create_app

    (tmp_path / ".env").write_text(
        "MARKETPLACE_ENVIRONMENT=test\n",
        encoding="utf-8",
    )
    (tmp_path / ".env.migration").write_text(
        "MARKETPLACE_MIGRATION_DB_PASSWORD=\n",
        encoding="utf-8",
    )

    application = create_app()
    with TestClient(application) as client:
        response = client.get("/api/v1/info")

    assert response.json() == {
        "service": "marketplace-backend-platform",
        "api_version": "v1",
    }
    with pytest.raises(ValidationError):
        MigrationSettings()


def test_example_file_names_the_migration_role() -> None:
    text = (_REPO_ROOT / ".env.migration.example").read_text(encoding="utf-8")

    assert "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator" in text
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD=replace-with-a-local-migration-password" in text
    assert "marketplace_app" not in text


def test_migration_dotenv_is_ignored_and_the_example_is_not() -> None:
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", ".env.migration"],
        cwd=_REPO_ROOT,
        check=False,
    )
    example = subprocess.run(
        ["git", "check-ignore", "-q", ".env.migration.example"],
        cwd=_REPO_ROOT,
        check=False,
    )

    assert ignored.returncode == 0
    assert example.returncode == 1


def test_dockerignore_excludes_migration_credentials() -> None:
    text = (_REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    patterns = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    assert ".env" in patterns
    assert ".env.*" in patterns
    assert "**/.env" in patterns
    assert "**/.env.*" in patterns


def _quote_dotenv_value(value: str, quote: str) -> str:
    if quote == "":
        return value
    return f"{quote}{value}{quote}"


def _assert_secret_absent(value: object, secret: str) -> None:
    """Fail without copying a credential into the assertion message."""
    if isinstance(value, str):
        visible = secret in value
    else:
        visible = secret in repr(value)
    if visible:
        raise AssertionError("migration credential appeared in a diagnostic")


def _assert_migration_diagnostics_hide_password(
    exc: BaseException,
    password: str,
) -> None:
    """Walk the exception callers actually receive."""
    _assert_secret_absent(str(exc), password)
    _assert_secret_absent(repr(exc), password)
    rendered = "".join(traceback.format_exception(exc))
    _assert_secret_absent(rendered, password)
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        _assert_secret_absent(str(current), password)
        _assert_secret_absent(repr(current), password)
        if isinstance(current, ValidationError):
            _assert_secret_absent(current.json(), password)
            _assert_secret_absent(current.json(indent=2), password)
            _assert_secret_absent(
                current.json(
                    include_url=False,
                    include_context=True,
                    include_input=True,
                ),
                password,
            )
            _assert_structure_hides_password(current.errors(), password)
            _assert_structure_hides_password(
                current.errors(include_url=True, include_context=True, include_input=True),
                password,
            )
        current = current.__cause__ or current.__context__
    if exc.__cause__ is not None or exc.__context__ is not None:
        raise AssertionError("migration validation error is chained")
    frame = exc.__traceback__
    while frame is not None:
        if frame.tb_frame.f_code.co_filename.endswith(
            "src/marketplace/core/migration_config.py"
        ):
            for value in frame.tb_frame.f_locals.values():
                _assert_secret_absent(value, password)
                if isinstance(value, SecretStr) and password in value.get_secret_value():
                    raise AssertionError("migration credential remained in a stack frame")
        frame = frame.tb_next


def _assert_structure_hides_password(value: object, password: str) -> None:
    if isinstance(value, SecretStr):
        raise AssertionError("validation diagnostic retained a SecretStr")
    if isinstance(value, (bytes, bytearray)):
        if password.encode() in bytes(value):
            raise AssertionError("migration credential appeared in a diagnostic")
        return
    if isinstance(value, str):
        _assert_secret_absent(value, password)
        return
    if isinstance(value, dict):
        for item in value.values():
            _assert_structure_hides_password(item, password)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_structure_hides_password(item, password)


@pytest.mark.parametrize(
    ("quote", "password", "defined"),
    [
        ("", "abc${ZZ_MISSING}xyz", None),
        ("", "${ZZ_MISSING}", None),
        ("", "abc${ZZ_DEFINED}xyz", _DEFINED_INTERPOLATION),
        ("", "abc$xyz", None),
        ("", "keep$$dollars", None),
        ("'", "abc${ZZ_MISSING}xyz", None),
        ('"', "abc${ZZ_MISSING}xyz", None),
        ("'", "abc${ZZ_DEFINED}xyz", _DEFINED_INTERPOLATION),
        ('"', "abc${ZZ_DEFINED}xyz", _DEFINED_INTERPOLATION),
        ("'", _SPECIAL_PASSWORD, None),
        ('"', _SPECIAL_PASSWORD, None),
    ],
)
def test_migration_dotenv_preserves_literal_passwords(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    quote: str,
    password: str,
    defined: str | None,
) -> None:
    monkeypatch.delenv("ZZ_MISSING", raising=False)
    monkeypatch.delenv("ZZ_DEFINED", raising=False)
    if defined is not None:
        monkeypatch.setenv("ZZ_DEFINED", defined)
    _write_location_env(tmp_path)
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                "MARKETPLACE_MIGRATION_DB_PASSWORD="
                + _quote_dotenv_value(password, quote),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = MigrationSettings()
    url = build_migration_url(settings)

    assert settings.migration_db_password.get_secret_value() == password
    assert settings.db_host == "from-app"
    assert "app-secret-value" not in repr(settings)
    assert isinstance(url, URL)
    assert url.password == password
    assert password not in str(url)
    assert password not in repr(url)
    if defined is not None:
        assert defined not in settings.migration_db_password.get_secret_value()
        assert defined not in (url.password or "")


def test_env_file_none_ignores_unexpanded_migration_dotenv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_location_env(tmp_path)
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_DB_HOST=from-file",
                "MARKETPLACE_DB_NAME=from-file",
                "MARKETPLACE_MIGRATION_DB_USER=from-file",
                'MARKETPLACE_MIGRATION_DB_PASSWORD="abc${ZZ_MISSING}xyz"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", _PASSWORD)

    settings = MigrationSettings(_env_file=None)

    assert settings.db_host == "from-env"
    assert settings.db_name == "marketplace"
    assert settings.migration_db_user == "marketplace_migrator"
    assert settings.migration_db_password.get_secret_value() == _PASSWORD
    assert "abc${ZZ_MISSING}xyz" not in repr(settings)


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("constructor", "missing-host"),
        ("environment", "missing-host"),
        ("constructor", "missing-name"),
        ("environment", "missing-name"),
        ("constructor", "missing-user"),
        ("environment", "missing-user"),
        ("constructor", "invalid-port"),
        ("environment", "invalid-port"),
        ("constructor", "port-out-of-range"),
        ("constructor", "invalid-password"),
        ("constructor-secret", "missing-host"),
        ("constructor-bytes", "missing-host"),
        ("constructor-bytes", "invalid-password"),
    ],
)
def test_validation_diagnostics_omit_the_migration_password(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    source: str,
    problem: str,
) -> None:
    password = _DIAGNOSTIC_PASSWORD
    logger = logging.getLogger("marketplace.migrations.runtime")
    with caplog.at_level(logging.DEBUG):
        try:
            _load_rejected_migration_settings(
                monkeypatch,
                source=source,
                problem=problem,
                password=password,
            )
        except ValidationError as exc:
            logger.exception("migration settings were rejected")
            failure: ValidationError | None = exc
        else:
            failure = None

    assert failure is not None
    assert "migration settings were rejected" in caplog.text
    assert password not in caplog.text
    _assert_migration_diagnostics_hide_password(failure, password)
    errors = failure.errors()
    if problem == "missing-host":
        assert any(
            error["loc"] == ("db_host",) and error["msg"] == "Field required"
            for error in errors
        )
    elif problem == "missing-name":
        assert any(error["loc"] == ("db_name",) and error["type"] == "missing" for error in errors)
    elif problem == "missing-user":
        assert any(
            error["loc"] == ("migration_db_user",) and error["type"] == "missing"
            for error in errors
        )
    elif problem == "invalid-port":
        assert any(
            error["loc"] == ("db_port",) and error["input"] == "not-a-port"
            for error in errors
        )
        assert "not-a-port" in failure.json()
    elif problem == "port-out-of-range":
        assert any(
            error["loc"] == ("db_port",)
            and error["msg"] == "Input should be greater than or equal to 1"
            for error in errors
        )
    else:
        assert any(
            error["loc"] == ("migration_db_password",)
            and "NUL" in error["msg"]
            and error.get("input") is None
            for error in errors
        )
        assert _DIAGNOSTIC_PASSWORD not in failure.json()


def _load_rejected_migration_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    source: str,
    problem: str,
    password: str,
) -> MigrationSettings:
    if problem == "invalid-password":
        password_text = f"{password}\x00"
    else:
        password_text = password
    if source == "constructor-secret":
        supplied_password: object = SecretStr(password_text)
    elif source == "constructor-bytes":
        supplied_password = password_text.encode()
    else:
        supplied_password = password_text
    values: dict[str, object] = {
        "db_host": "db.example",
        "db_name": "marketplace",
        "migration_db_user": "marketplace_migrator",
        "migration_db_password": supplied_password,
        "_env_file": None,
    }
    if problem == "invalid-port":
        values["db_port"] = "not-a-port"
    elif problem == "port-out-of-range":
        values["db_port"] = 0
    if problem == "missing-host":
        values.pop("db_host")
    elif problem == "missing-name":
        values.pop("db_name")
    elif problem == "missing-user":
        values.pop("migration_db_user")
    if source == "environment":
        env_names = {
            "db_host": "MARKETPLACE_DB_HOST",
            "db_name": "MARKETPLACE_DB_NAME",
            "migration_db_user": "MARKETPLACE_MIGRATION_DB_USER",
            "migration_db_password": "MARKETPLACE_MIGRATION_DB_PASSWORD",
            "db_port": "MARKETPLACE_DB_PORT",
        }
        for field, env_name in env_names.items():
            if field not in values:
                continue
            monkeypatch.setenv(env_name, str(values[field]))
        return MigrationSettings(_env_file=None)
    return MigrationSettings(**values)


def _location_kwargs(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "db_host": "db.example",
        "db_name": "marketplace",
        "migration_db_user": "marketplace_migrator",
        "_env_file": None,
    }
    values.update(overrides)
    return values


def _write_password_file(directory: Path, contents: bytes, name: str = "migration-password") -> Path:
    path = directory / name
    path.write_bytes(contents)
    return path


def _require(condition: bool) -> None:
    if not condition:
        raise AssertionError("migration credential check failed")


_LITERAL_PASSWORDS = (
    "abc$xyz",
    "keep$$dollars",
    "abc${ZZ_MISSING}xyz",
    "${ZZ_MISSING}",
    "abc${ZZ_DEFINED}xyz",
    "100% sure",
    "quote'and\"quote",
    "back\\slash",
    _SPECIAL_PASSWORD,
    " \tlead-and-trail\t ",
)


def test_example_file_documents_exclusive_password_sources() -> None:
    text = (_REPO_ROOT / ".env.migration.example").read_text(encoding="utf-8")
    file_lines = [
        line
        for line in text.splitlines()
        if "MARKETPLACE_MIGRATION_DB_PASSWORD_FILE" in line
    ]

    _require(bool(file_lines))
    _require(all(line.lstrip().startswith("#") for line in file_lines))
    _require(
        any(
            ".secrets/marketplace_migration_db_password" in line for line in file_lines
        )
    )
    _require("set exactly one" in text.casefold() or "exactly one" in text.casefold())


def test_secret_file_convention_is_ignored_by_git_and_docker() -> None:
    ignored = subprocess.run(
        [
            "git",
            "check-ignore",
            "-q",
            "--no-index",
            ".secrets/marketplace_migration_db_password",
        ],
        cwd=_REPO_ROOT,
        check=False,
    )
    dockerignore = (_REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    patterns = [
        line.strip()
        for line in dockerignore.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    _require(ignored.returncode == 0)
    _require(".secrets" in patterns or ".secrets/" in patterns)
    _require("**/.secrets" in patterns or "**/.secrets/" in patterns)


def test_direct_password_bytes_are_accepted() -> None:
    settings = MigrationSettings(
        **_location_kwargs(migration_db_password=_SPECIAL_PASSWORD.encode())
    )
    url = build_migration_url(settings)

    _require(settings.migration_db_password.get_secret_value() == _SPECIAL_PASSWORD)
    _require(url.password == _SPECIAL_PASSWORD)
    _assert_secret_absent(str(url), _SPECIAL_PASSWORD)
    _assert_secret_absent(repr(settings), _SPECIAL_PASSWORD)


def test_model_validate_accepts_bytes_and_hides_failures() -> None:
    password = "synth-model-validate-password"
    loaded = MigrationSettings.model_validate(
        {
            "db_host": "db.example",
            "db_name": "marketplace",
            "migration_db_user": "marketplace_migrator",
            "migration_db_password": password.encode(),
        }
    )
    _require(loaded.migration_db_password.get_secret_value() == password)

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings.model_validate(
            {
                "db_name": "marketplace",
                "migration_db_user": "marketplace_migrator",
                "migration_db_password": password.encode(),
            }
        )

    _require(any(error["loc"] == ("db_host",) for error in exc_info.value.errors()))
    _assert_migration_diagnostics_hide_password(exc_info.value, password)


@pytest.mark.parametrize(
    "value",
    [1, 1.5, True, ["sentinel-in-list"], {"nested": "sentinel-in-dict"}],
)
def test_unsupported_password_types_are_rejected(value: object) -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_location_kwargs(migration_db_password=value))

    _require("str, bytes, or SecretStr" in str(exc_info.value))
    if isinstance(value, list):
        _assert_migration_diagnostics_hide_password(exc_info.value, "sentinel-in-list")
    if isinstance(value, dict):
        _assert_migration_diagnostics_hide_password(exc_info.value, "sentinel-in-dict")


def test_invalid_utf8_password_bytes_are_rejected() -> None:
    password = "synth-invalid-utf8-password"
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(
            **_location_kwargs(migration_db_password=password.encode() + b"\xff")
        )

    _require("valid UTF-8" in str(exc_info.value))
    _assert_migration_diagnostics_hide_password(exc_info.value, password)


def test_environment_password_is_literal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZZ_DEFINED", _DEFINED_INTERPOLATION)
    monkeypatch.delenv("ZZ_MISSING", raising=False)
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", "abc${ZZ_DEFINED}xyz$$")

    settings = MigrationSettings(_env_file=None)

    _require(settings.migration_db_password.get_secret_value() == "abc${ZZ_DEFINED}xyz$$")
    _require(_DEFINED_INTERPOLATION not in settings.migration_db_password.get_secret_value())


@pytest.mark.parametrize("password", _LITERAL_PASSWORDS)
@pytest.mark.parametrize("ending", (b"", b"\n", b"\r\n"))
def test_password_file_preserves_literal_contents(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    password: str,
    ending: bytes,
) -> None:
    monkeypatch.setenv("ZZ_DEFINED", _DEFINED_INTERPOLATION)
    monkeypatch.delenv("ZZ_MISSING", raising=False)
    path = _write_password_file(tmp_path, password.encode() + ending)

    settings = MigrationSettings(**_location_kwargs(migration_db_password_file=path))
    url = build_migration_url(settings)

    _require(settings.migration_db_password.get_secret_value() == password)
    _require(settings.migration_db_password_file == str(path))
    _require(url.password == password)
    _assert_secret_absent(str(url), password)
    _assert_secret_absent(repr(settings), password)
    if _DEFINED_INTERPOLATION:
        _require(_DEFINED_INTERPOLATION not in settings.migration_db_password.get_secret_value())


def test_password_file_from_the_environment_is_literal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    password = "abc${ZZ_DEFINED}xyz"
    monkeypatch.setenv("ZZ_DEFINED", _DEFINED_INTERPOLATION)
    path = _write_password_file(tmp_path, f"'{password}'\n".encode())
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "db.example")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("marketplace_migration_db_user", "marketplace_migrator")
    monkeypatch.setenv("marketplace_migration_db_password_file", str(path))

    settings = MigrationSettings(_env_file=None)

    _require(settings.migration_db_password.get_secret_value() == f"'{password}'")
    _require(_DEFINED_INTERPOLATION not in settings.migration_db_password.get_secret_value())


def test_password_file_in_migration_dotenv_overrides_nothing_else(tmp_path: Path) -> None:
    password = "file-literal-$value"
    path = _write_password_file(tmp_path, password.encode())
    _write_location_env(tmp_path)
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                f"MARKETPLACE_MIGRATION_DB_PASSWORD_FILE={path}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = MigrationSettings()

    _require(settings.db_host == "from-app")
    _require(settings.migration_db_password.get_secret_value() == password)
    _assert_secret_absent(repr(settings), "app-secret-value")


def test_environment_password_file_overrides_dotenv_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = "selected-file-password"
    other = "unselected-file-password"
    selected_path = _write_password_file(tmp_path, selected.encode(), name="selected")
    other_path = _write_password_file(tmp_path, other.encode(), name="other")
    _write_location_env(tmp_path)
    (tmp_path / ".env.migration").write_text(
        "\n".join(
            [
                "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                f"MARKETPLACE_MIGRATION_DB_PASSWORD_FILE={other_path}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD_FILE", str(selected_path))

    settings = MigrationSettings()

    _require(settings.migration_db_password.get_secret_value() == selected)
    _assert_secret_absent(repr(settings), other)


def test_constructor_password_file_overrides_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = "constructor-file-password"
    other = "environment-file-password"
    selected_path = _write_password_file(tmp_path, selected.encode() + b"\n", name="selected")
    other_path = _write_password_file(tmp_path, other.encode() + b"\r\n", name="other")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD_FILE", str(other_path))

    settings = MigrationSettings(**_location_kwargs(migration_db_password_file=selected_path))

    _require(settings.migration_db_password.get_secret_value() == selected)
    _assert_secret_absent(repr(settings), other)


@pytest.mark.parametrize(
    "contents",
    [b"", b"\n", b"\r\n", b"   ", b" \t\n", b"\t"],
)
def test_empty_password_files_are_rejected(tmp_path: Path, contents: bytes) -> None:
    path = _write_password_file(tmp_path, contents)

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_location_kwargs(migration_db_password_file=path))

    _require("empty or whitespace-only" in str(exc_info.value))


@pytest.mark.parametrize(
    "contents",
    [
        b"top\nbottom",
        b"top\r\nbottom\r\n",
        b"trailing\n\n",
        b"carriage\r",
        "line\u2028break".encode(),
        "line\u2029break\n".encode(),
    ],
)
def test_embedded_line_breaks_are_rejected(tmp_path: Path, contents: bytes) -> None:
    sentinel = "line-break-sentinel"
    payload = sentinel.encode() + b"-" + contents
    path = _write_password_file(tmp_path, payload)

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings(**_location_kwargs(migration_db_password_file=path))

    _require("single line" in str(exc_info.value))
    _assert_migration_diagnostics_hide_password(exc_info.value, sentinel)


def test_password_file_rejects_nul_and_invalid_utf8(tmp_path: Path) -> None:
    sentinel = "file-byte-sentinel"
    nul_path = _write_password_file(tmp_path, sentinel.encode() + b"\x00more\n", name="nul")
    utf8_path = _write_password_file(tmp_path, sentinel.encode() + b"\xff", name="utf8")

    with pytest.raises(ValidationError) as nul_error:
        MigrationSettings(**_location_kwargs(migration_db_password_file=nul_path))
    with pytest.raises(ValidationError) as utf8_error:
        MigrationSettings(**_location_kwargs(migration_db_password_file=utf8_path))

    _require("NUL" in str(nul_error.value))
    _require("valid UTF-8" in str(utf8_error.value))
    _assert_migration_diagnostics_hide_password(nul_error.value, sentinel)
    _assert_migration_diagnostics_hide_password(utf8_error.value, sentinel)


def test_missing_and_malformed_password_files_are_rejected(tmp_path: Path) -> None:
    missing = tmp_path / "missing-password"
    with pytest.raises(ValidationError) as missing_error:
        MigrationSettings(**_location_kwargs(migration_db_password_file=missing))
    with pytest.raises(ValidationError) as directory_error:
        MigrationSettings(**_location_kwargs(migration_db_password_file=tmp_path))
    with pytest.raises(ValidationError) as empty_error:
        MigrationSettings(**_location_kwargs(migration_db_password_file="  "))
    with pytest.raises(ValidationError) as type_error:
        MigrationSettings(
            **_location_kwargs(migration_db_password_file={"path": "sentinel-path-object"})
        )

    _require("does not exist" in str(missing_error.value))
    _require(str(missing) in str(missing_error.value))
    _require("not a file" in str(directory_error.value))
    _require("must not be empty" in str(empty_error.value))
    _require("must be a string" in str(type_error.value))
    _assert_secret_absent(str(type_error.value), "sentinel-path-object")


def test_unreadable_password_file_does_not_include_contents(tmp_path: Path) -> None:
    sentinel = "unreadable-file-sentinel"
    path = _write_password_file(tmp_path, sentinel.encode() + b"\n")
    path.chmod(0)
    try:
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(**_location_kwargs(migration_db_password_file=path))
    finally:
        path.chmod(0o600)

    _require("not readable" in str(exc_info.value))
    _assert_migration_diagnostics_hide_password(exc_info.value, sentinel)


@pytest.mark.parametrize(
    "setup",
    ["constructor", "environment", "dotenv", "environment-and-dotenv"],
)
def test_direct_password_and_password_file_are_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    setup: str,
) -> None:
    sentinel = "ambiguous-password-sentinel"
    path = _write_password_file(tmp_path, (sentinel + "-from-file").encode())
    if setup == "constructor":
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(
                **_migration_kwargs(
                    migration_db_password=sentinel,
                    migration_db_password_file=tmp_path / "missing-on-purpose",
                )
            )
    elif setup == "environment":
        monkeypatch.setenv("MARKETPLACE_DB_HOST", "db.example")
        monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", sentinel)
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD_FILE", str(path))
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(_env_file=None)
    elif setup == "dotenv":
        _write_location_env(tmp_path)
        (tmp_path / ".env.migration").write_text(
            "\n".join(
                [
                    "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                    f"MARKETPLACE_MIGRATION_DB_PASSWORD={sentinel}",
                    f"MARKETPLACE_MIGRATION_DB_PASSWORD_FILE={path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings()
    else:
        _write_location_env(tmp_path)
        (tmp_path / ".env.migration").write_text(
            "\n".join(
                [
                    "MARKETPLACE_MIGRATION_DB_USER=marketplace_migrator",
                    f"MARKETPLACE_MIGRATION_DB_PASSWORD_FILE={path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", sentinel)
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings()

    _require("set only one" in str(exc_info.value))
    _require("does not exist" not in str(exc_info.value))
    _assert_migration_diagnostics_hide_password(exc_info.value, sentinel)
    _assert_migration_diagnostics_hide_password(exc_info.value, sentinel + "-from-file")


def test_migration_dotenv_is_parsed_once_without_expansion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from dotenv import dotenv_values
    from pydantic_settings.sources.providers import dotenv as dotenv_provider

    import marketplace.core.migration_config as migration_config

    calls: list[bool] = []
    real = dotenv_values

    def spy(*args: object, **kwargs: object) -> dict[str, str | None]:
        calls.append(kwargs.get("interpolate") is False)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    builtin: list[object] = []
    real_builtin = dotenv_provider.dotenv_values

    def builtin_spy(*args: object, **kwargs: object) -> dict[str, str | None]:
        builtin.append(args[0] if args else kwargs.get("dotenv_path"))
        return real_builtin(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(migration_config, "dotenv_values", spy)
    monkeypatch.setattr(dotenv_provider, "dotenv_values", builtin_spy)
    _write_location_env(tmp_path)
    _write_migration_env(tmp_path, password="abc${ZZ_MISSING}xyz")

    settings = MigrationSettings()

    _require(calls == [True])
    _require(all(".env.migration" not in str(item) for item in builtin))
    _require(settings.migration_db_password.get_secret_value() == "abc${ZZ_MISSING}xyz")

    calls.clear()
    builtin.clear()
    with pytest.raises(ValidationError):
        MigrationSettings(_env_file=None)
    _require(calls == [])


@pytest.mark.parametrize("outcome", ["success", "missing-field", "ambiguous"])
def test_settings_debug_logs_hide_the_migration_password(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    outcome: str,
) -> None:
    password = "synth-debug-log-password"
    monkeypatch.setenv("PYDANTIC_SETTINGS_DEBUG", "1")
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "db.example")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", password)
    application_logger = logging.getLogger("marketplace.tests.migration")
    if outcome == "missing-field":
        monkeypatch.delenv("MARKETPLACE_DB_HOST")
    if outcome == "ambiguous":
        path = _write_password_file(tmp_path, b"other-debug-file-secret\n")
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD_FILE", str(path))

    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="pydantic_settings"):
        application_logger.debug("application-log-marker")
        if outcome == "success":
            settings = MigrationSettings(_env_file=None)
            failure: ValidationError | None = None
        else:
            settings = None
            with pytest.raises(ValidationError) as exc_info:
                MigrationSettings(_env_file=None)
            failure = exc_info.value

    _require("Resolving settings" in caplog.text)
    _require("application-log-marker" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_secret_absent(caplog.text, "other-debug-file-secret")
    if settings is not None:
        _require(settings.migration_db_password.get_secret_value() == password)
    if failure is not None:
        _assert_migration_diagnostics_hide_password(failure, password)


def test_password_file_failure_hides_contents_and_keeps_other_inputs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    password = "synth-file-missing-host"
    path = _write_password_file(tmp_path, password.encode() + b"\n")
    monkeypatch.setenv("PYDANTIC_SETTINGS_DEBUG", "1")
    logger = logging.getLogger("marketplace.migrations.runtime")

    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="pydantic_settings"):
        try:
            MigrationSettings(
                db_name="marketplace",
                migration_db_user="marketplace_migrator",
                migration_db_password_file=path,
                _env_file=None,
            )
        except ValidationError as exc:
            logger.exception("migration settings were rejected")
            missing_host: ValidationError | None = exc
        else:
            missing_host = None
        with pytest.raises(ValidationError) as invalid_port:
            MigrationSettings(
                **_location_kwargs(db_port="not-a-port", migration_db_password_file=path)
            )

    _require(missing_host is not None)
    assert missing_host is not None

    _require("Resolving settings" in caplog.text)
    _require("migration settings were rejected" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _require(
        any(
            error["loc"] == ("db_host",) and error["msg"] == "Field required"
            for error in missing_host.errors()
        )
    )
    _require(
        any(
            error["loc"] == ("db_port",) and error.get("input") == "not-a-port"
            for error in invalid_port.value.errors()
        )
    )
    _assert_migration_diagnostics_hide_password(missing_host, password)
    _assert_migration_diagnostics_hide_password(invalid_port.value, password)


def test_password_file_debug_log_hides_file_contents(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    password = "synth-file-debug-password"
    path = _write_password_file(tmp_path, password.encode() + b"\n")
    monkeypatch.setenv("PYDANTIC_SETTINGS_DEBUG", "1")

    with caplog.at_level(logging.DEBUG, logger="pydantic_settings"):
        settings = MigrationSettings(**_location_kwargs(migration_db_password_file=path))

    _require("Resolving settings" in caplog.text)
    _require(settings.migration_db_password.get_secret_value() == password)
    _assert_secret_absent(caplog.text, password)


def test_application_dotenv_rejects_a_migration_password_file(tmp_path: Path) -> None:
    sentinel = "app-dotenv-file-sentinel"
    (tmp_path / ".env").write_text(
        f"MARKETPLACE_MIGRATION_DB_PASSWORD_FILE=/tmp/{sentinel}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError) as exc_info:
        Settings()

    _assert_secret_absent(str(exc_info.value), sentinel)


_FIELD_PASSWORD_KEYS = (
    "migration_db_password",
    "MIGRATION_DB_PASSWORD",
)
_ENV_PASSWORD_KEYS = (
    "MARKETPLACE_MIGRATION_DB_PASSWORD",
    "marketplace_migration_db_password",
)
_PASSWORD_CONSTRUCTOR_KEYS = _FIELD_PASSWORD_KEYS + _ENV_PASSWORD_KEYS
_CONFLICTING_PASSWORD_KEY_PAIRS = (
    ("migration_db_password", "MIGRATION_DB_PASSWORD"),
    ("MIGRATION_DB_PASSWORD", "migration_db_password"),
    ("migration_db_password", "marketplace_migration_db_password"),
    ("MARKETPLACE_MIGRATION_DB_PASSWORD", "marketplace_migration_db_password"),
)


def _mapping_with_password_key(
    key: str,
    password: object,
    **extra: object,
) -> dict[str, object]:
    values: dict[str, object] = {
        "db_host": "db.example",
        "db_name": "marketplace",
        "migration_db_user": "marketplace_migrator",
        key: password,
        "_env_file": None,
    }
    values.update(extra)
    return values


def _load_settings_mapping(entry: str, values: dict[str, object]) -> MigrationSettings:
    if entry == "model_validate":
        return MigrationSettings.model_validate(values)
    return MigrationSettings(**values)


def _capture_settings_debug(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    action: object,
) -> object:
    """Run one load with the real settings debug switch and DEBUG logs."""
    monkeypatch.setenv("PYDANTIC_SETTINGS_DEBUG", "1")
    logger = logging.getLogger("marketplace.tests.migration")
    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="pydantic_settings"):
        logger.debug("application-log-marker")
        if not callable(action):
            raise AssertionError("settings debug action must be callable")
        return action()


@pytest.mark.parametrize("key", _PASSWORD_CONSTRUCTOR_KEYS)
@pytest.mark.parametrize("entry", ["constructor", "model_validate"])
def test_constructor_password_keys_are_protected(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    key: str,
    entry: str,
) -> None:
    password = "synth-constructor-key-password"
    env_password = "synth-unselected-env-password"
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", env_password)
    values = _mapping_with_password_key(key, password)

    def load() -> MigrationSettings | ValidationError:
        if key in _FIELD_PASSWORD_KEYS:
            return _load_settings_mapping(entry, values)
        with pytest.raises(ValidationError) as exc_info:
            _load_settings_mapping(entry, values)
        return exc_info.value

    loaded = _capture_settings_debug(monkeypatch, caplog, load)

    _require("application-log-marker" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_secret_absent(caplog.text, env_password)
    if isinstance(loaded, MigrationSettings):
        _require("Resolving settings" in caplog.text)
        _require(loaded.migration_db_password.get_secret_value() == password)
        _assert_secret_absent(repr(loaded), password)
        _assert_secret_absent(repr(loaded), env_password)
        return
    _require(isinstance(loaded, ValidationError))
    _require("unsupported migration password alias" in str(loaded))
    _require("Resolving settings" not in caplog.text)
    _assert_migration_diagnostics_hide_password(loaded, password)
    _assert_migration_diagnostics_hide_password(loaded, env_password)
    _require(
        any(
            error["loc"] == ("migration_db_password",) and error.get("input") is None
            for error in loaded.errors()
        )
    )


@pytest.mark.parametrize("key", _PASSWORD_CONSTRUCTOR_KEYS)
@pytest.mark.parametrize("entry", ["constructor", "model_validate"])
def test_constructor_password_keys_hide_unsuccessful_loads(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    key: str,
    entry: str,
) -> None:
    password = "synth-constructor-failure-password"
    if key in _FIELD_PASSWORD_KEYS:
        values = _mapping_with_password_key(key, password, db_port="not-a-port")
    else:
        values = _mapping_with_password_key(key, {"nested": password})

    def load() -> ValidationError:
        with pytest.raises(ValidationError) as exc_info:
            _load_settings_mapping(entry, values)
        return exc_info.value

    failure = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(failure, ValidationError))

    _require("application-log-marker" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_migration_diagnostics_hide_password(failure, password)
    if key in _FIELD_PASSWORD_KEYS:
        _require("Resolving settings" in caplog.text)
        _require(
            any(
                error["loc"] == ("db_port",) and error.get("input") == "not-a-port"
                for error in failure.errors()
            )
        )
        return
    _require("Resolving settings" not in caplog.text)
    _require("unsupported migration password alias" in str(failure))


@pytest.mark.parametrize("keys", _CONFLICTING_PASSWORD_KEY_PAIRS)
@pytest.mark.parametrize("entry", ["constructor", "model_validate"])
def test_conflicting_password_aliases_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    keys: tuple[str, str],
    entry: str,
) -> None:
    first = "synth-conflict-password-one"
    second = "synth-conflict-password-two"
    values = _mapping_with_password_key(keys[0], first)
    values[keys[1]] = second

    def load() -> ValidationError:
        with pytest.raises(ValidationError) as exc_info:
            _load_settings_mapping(entry, values)
        return exc_info.value

    failure = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(failure, ValidationError))

    _require(str(failure).count("conflicting migration password aliases") == 1)
    _require("Resolving settings" not in caplog.text)
    _assert_secret_absent(caplog.text, first)
    _assert_secret_absent(caplog.text, second)
    _assert_migration_diagnostics_hide_password(failure, first)
    _assert_migration_diagnostics_hide_password(failure, second)
    _require(
        any(
            error["loc"] == ("migration_db_password",) and error.get("input") is None
            for error in failure.errors()
        )
    )


def test_case_variant_password_bytes_are_sealed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "synth-alias-bytes-password"

    def load() -> MigrationSettings:
        return MigrationSettings(
            **_mapping_with_password_key("MIGRATION_DB_PASSWORD", password.encode())
        )

    settings = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(settings, MigrationSettings))

    _require("Resolving settings" in caplog.text)
    _require(settings.migration_db_password.get_secret_value() == password)
    _assert_secret_absent(caplog.text, password)
    _assert_secret_absent(repr(settings), password)


def test_case_variant_unsupported_password_type_is_hidden(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "synth-alias-type-password"

    def load() -> ValidationError:
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(
                **_mapping_with_password_key(
                    "MIGRATION_DB_PASSWORD",
                    {"nested": password},
                )
            )
        return exc_info.value

    failure = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(failure, ValidationError))

    _require("str, bytes, or SecretStr" in str(failure))
    _require("Resolving settings" not in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_migration_diagnostics_hide_password(failure, password)


def test_case_variant_password_remains_exclusive_with_a_password_file(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    password = "synth-alias-ambiguous-password"

    def load() -> ValidationError:
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings(
                **_mapping_with_password_key(
                    "MIGRATION_DB_PASSWORD",
                    password,
                    migration_db_password_file=tmp_path / "missing-password",
                )
            )
        return exc_info.value

    failure = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(failure, ValidationError))

    _require("set only one" in str(failure))
    _require("does not exist" not in str(failure))
    _require("Resolving settings" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_migration_diagnostics_hide_password(failure, password)


def test_lowercase_environment_password_still_loads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = "synth-lowercase-env-password"
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("marketplace_migration_db_user", "marketplace_migrator")
    monkeypatch.setenv("marketplace_migration_db_password", password)

    settings = MigrationSettings(_env_file=None)

    _require(settings.db_host == "from-env")
    _require(settings.migration_db_user == "marketplace_migrator")
    _require(settings.migration_db_password.get_secret_value() == password)
    _assert_secret_absent(repr(settings), password)


def test_model_validate_loads_environment_settings(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "synth-validate-env-password"
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_DB_NAME", "marketplace")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", password)

    def load() -> MigrationSettings:
        return MigrationSettings.model_validate({})

    settings = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(settings, MigrationSettings))

    _require(settings.db_host == "from-env")
    _require(settings.db_name == "marketplace")
    _require(settings.migration_db_user == "marketplace_migrator")
    _require(settings.migration_db_password.get_secret_value() == password)
    _require(settings.db_port is None)
    _require("Resolving settings" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_secret_absent(repr(settings), password)


def test_model_validate_loads_dotenv_settings(tmp_path: Path) -> None:
    password = "synth-validate-dotenv-password"
    _write_location_env(tmp_path, host="from-app")
    _write_migration_env(tmp_path, host="from-migration", password=password)

    settings = MigrationSettings.model_validate({})

    _require(settings.db_host == "from-migration")
    _require(settings.db_port == DEFAULT_DATABASE_PORT)
    _require(settings.db_name == "marketplace")
    _require(settings.migration_db_user == "marketplace_migrator")
    _require(settings.migration_db_password.get_secret_value() == password)
    _assert_secret_absent(repr(settings), password)
    _assert_secret_absent(repr(settings), "app-secret-value")


def test_model_validate_prefers_explicit_mapping_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dotenv_password = "synth-validate-dotenv-secret"
    env_password = "synth-validate-env-secret"
    mapping_password = "synth-validate-mapping-secret"
    _write_location_env(tmp_path, host="from-app")
    _write_migration_env(tmp_path, host="from-migration", password=dotenv_password)
    monkeypatch.setenv("MARKETPLACE_DB_HOST", "from-env")
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", env_password)

    from_sources = MigrationSettings.model_validate({})
    from_mapping = MigrationSettings.model_validate(
        {
            "db_host": "from-mapping",
            "migration_db_password": mapping_password,
        }
    )

    _require(from_sources.db_host == "from-env")
    _require(from_sources.db_name == "marketplace")
    _require(from_sources.migration_db_user == "marketplace_migrator")
    _require(from_sources.migration_db_password.get_secret_value() == env_password)
    _require(from_mapping.db_host == "from-mapping")
    _require(from_mapping.db_name == "marketplace")
    _require(from_mapping.migration_db_user == "marketplace_migrator")
    _require(from_mapping.migration_db_password.get_secret_value() == mapping_password)
    _assert_secret_absent(repr(from_sources), dotenv_password)
    _assert_secret_absent(repr(from_mapping), dotenv_password)
    _assert_secret_absent(repr(from_mapping), env_password)
    _assert_secret_absent(repr(from_mapping), "app-secret-value")


def test_model_validate_env_file_none_skips_dotenv_files(tmp_path: Path) -> None:
    password = "synth-skipped-dotenv-password"
    _write_location_env(tmp_path)
    _write_migration_env(tmp_path, password=password)

    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings.model_validate({"_env_file": None})

    _require(any(error["type"] == "missing" for error in exc_info.value.errors()))
    _assert_migration_diagnostics_hide_password(exc_info.value, password)
    _assert_migration_diagnostics_hide_password(exc_info.value, "app-secret-value")


def test_model_validate_rejects_missing_configuration() -> None:
    with pytest.raises(ValidationError) as exc_info:
        MigrationSettings.model_validate({})

    errors = exc_info.value.errors()
    for field in ("db_host", "db_name", "migration_db_user", "migration_db_password"):
        _require(
            any(error["loc"] == (field,) and error["type"] == "missing" for error in errors)
        )
        _require(all(error.get("input") is None for error in errors if error["loc"] == (field,)))


def test_model_validate_structured_errors_hide_the_password(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "synth-validate-error-password"

    def load() -> tuple[ValidationError, ValidationError]:
        with pytest.raises(ValidationError) as missing:
            MigrationSettings.model_validate(
                {
                    "db_name": "marketplace",
                    "migration_db_user": "marketplace_migrator",
                    "migration_db_password": password,
                    "_env_file": None,
                }
            )
        with pytest.raises(ValidationError) as invalid_port:
            MigrationSettings.model_validate(
                {
                    "db_host": "db.example",
                    "db_name": "marketplace",
                    "migration_db_user": "marketplace_migrator",
                    "migration_db_password": password,
                    "db_port": "not-a-port",
                    "_env_file": None,
                }
            )
        return missing.value, invalid_port.value

    loaded = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(loaded, tuple))
    missing_host, invalid_port = loaded

    _require("Resolving settings" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_migration_diagnostics_hide_password(missing_host, password)
    _assert_migration_diagnostics_hide_password(invalid_port, password)
    _require(
        any(
            error["loc"] == ("db_host",) and error["msg"] == "Field required"
            for error in missing_host.errors()
        )
    )
    _require(
        any(
            error["loc"] == ("db_port",) and error.get("input") == "not-a-port"
            for error in invalid_port.errors()
        )
    )


def test_model_validate_loads_a_password_file(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    password = "synth-validate-file-password"
    path = _write_password_file(tmp_path, password.encode() + b"\n")

    def load() -> MigrationSettings:
        return MigrationSettings.model_validate(
            _mapping_with_password_key("migration_db_password_file", str(path))
        )

    settings = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(settings, MigrationSettings))

    _require(settings.migration_db_password.get_secret_value() == password)
    _require(settings.migration_db_password_file == str(path))
    _require("Resolving settings" in caplog.text)
    _assert_secret_absent(caplog.text, password)
    _assert_secret_absent(repr(settings), password)


@pytest.mark.parametrize("setup", ["mapping", "environment-file"])
def test_model_validate_rejects_conflicting_password_sources(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    setup: str,
) -> None:
    direct = "synth-validate-direct-password"
    file_password = "synth-validate-file-password"
    path = _write_password_file(tmp_path, file_password.encode() + b"\n")
    if setup == "environment-file":
        monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD_FILE", str(path))
        values = _mapping_with_password_key("migration_db_password", direct)
    else:
        values = _mapping_with_password_key(
            "migration_db_password",
            direct,
            migration_db_password_file=path,
        )

    def load() -> ValidationError:
        with pytest.raises(ValidationError) as exc_info:
            MigrationSettings.model_validate(values)
        return exc_info.value

    failure = _capture_settings_debug(monkeypatch, caplog, load)
    _require(isinstance(failure, ValidationError))

    _require("set only one" in str(failure))
    _require("Resolving settings" in caplog.text)
    _assert_secret_absent(caplog.text, direct)
    _assert_secret_absent(caplog.text, file_password)
    _assert_migration_diagnostics_hide_password(failure, direct)
    _assert_migration_diagnostics_hide_password(failure, file_password)
