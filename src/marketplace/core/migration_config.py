"""Migration connection settings, separate from application startup.

Online Alembic commands load this model. FastAPI startup does not.
Host, port, and database name are the application database location.
The migration login is independent of MARKETPLACE_DB_USER and
MARKETPLACE_DB_PASSWORD.

The password is loaded on its own and stored as a SecretStr before
pydantic-settings records source diagnostics. Constructor keys that
match the password field in any case are sealed. Constructor keys that
use the environment variable's name are rejected. A direct password and
a password file are mutually exclusive across constructor arguments, the
environment, and `.env.migration`.
"""

import os
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, Any

from dotenv import dotenv_values
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    SettingsError,
)
from pydantic_settings.sources.utils import parse_env_vars
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine
from sqlalchemy.pool import NullPool

from marketplace.core.config import DEFAULT_DATABASE_PORT
from marketplace.core.database import CONNECT_TIMEOUT_SECONDS, DRIVER_NAME

MIGRATION_ENV_FILE = ".env.migration"
APPLICATION_ENV_FILE = ".env"
_LOCATION_FIELDS = frozenset({"db_host", "db_port", "db_name"})
_PASSWORD_FIELD = "migration_db_password"
_PASSWORD_FILE_FIELD = "migration_db_password_file"
_PASSWORD_ENV_KEY = "marketplace_migration_db_password"
_CONFLICTING_PASSWORD_ALIASES = "conflicting migration password aliases"
_UNSUPPORTED_PASSWORD_ALIAS = "unsupported migration password alias"
_AMBIGUOUS_PASSWORD = (
    "set only one of MARKETPLACE_MIGRATION_DB_PASSWORD "
    "and MARKETPLACE_MIGRATION_DB_PASSWORD_FILE"
)
_PASSWORD_TYPE = "migration password must be str, bytes, or SecretStr"
_PASSWORD_UTF8 = "migration password must be valid UTF-8"
_LINE_BREAKS = ("\n", "\r", "\u2028", "\u2029")


class _Missing:
    """A value that was not present in a mapping."""


class _DefaultEnvFile:
    """A constructor call that did not pass ``_env_file``."""


_MISSING = _Missing()
_DEFAULT_ENV_FILE = _DefaultEnvFile()
_MigrationEnvFile = Path | str | Sequence[Path | str] | None
_requested_env_file: ContextVar[_MigrationEnvFile | _DefaultEnvFile] = ContextVar(
    "marketplace_migration_env_file",
    default=_DEFAULT_ENV_FILE,
)


def _reject_blank_or_nul(value: str) -> str:
    """Reject a blank or NUL value and preserve every other character."""
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    if value.strip() == "":
        raise ValueError("must not be empty or whitespace-only")
    return value


def _allowed_env_names(settings_cls: type[BaseSettings]) -> frozenset[str]:
    prefix = str(settings_cls.model_config.get("env_prefix", ""))
    return frozenset(f"{prefix}{name}".upper() for name in settings_cls.model_fields)


def _unrecognized_migration_keys(
    file_vars: Mapping[str, str | None],
    settings_cls: type[BaseSettings],
) -> list[str]:
    """Return unknown non-empty key names without copying their values."""
    allowed = _allowed_env_names(settings_cls)
    unrecognized: list[str] = []
    for key, value in file_vars.items():
        if not key or value in (None, ""):
            continue
        if key.upper() not in allowed:
            unrecognized.append(key)
    return unrecognized


def _coerce_password(value: object) -> SecretStr:
    """Wrap a supported password and leave the original object behind."""
    if isinstance(value, SecretStr):
        return value
    if isinstance(value, str):
        return SecretStr(value)
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is None:
            raise ValueError(_PASSWORD_UTF8)
        sealed = SecretStr(text)
        del text
        return sealed
    raise ValueError(_PASSWORD_TYPE)


def _password_input_error(message: str) -> ValidationError:
    """Build a password error that has no submitted value."""
    detail: InitErrorDetails = {
        "type": "value_error",
        "loc": (_PASSWORD_FIELD,),
        "input": None,
        "ctx": {"error": message},
    }
    return ValidationError.from_exception_data(
        "MigrationSettings",
        [detail],
        hide_input=True,
    )


def _password_alias_kind(key: object) -> str | None:
    """Classify a constructor key that can carry the migration password."""
    if not isinstance(key, str):
        return None
    folded = key.casefold()
    if folded == _PASSWORD_FIELD:
        return "field"
    if folded == _PASSWORD_ENV_KEY:
        return "env"
    return None


def _prepare_constructor_password(values: dict[str, Any]) -> None:
    """Seal or reject password constructor keys before settings diagnostics.

    One field-name spelling is sealed. The environment-variable spelling is
    not a constructor alias. More than one spelling is a conflict.
    """
    field_keys = [key for key in values if _password_alias_kind(key) == "field"]
    env_keys = [key for key in values if _password_alias_kind(key) == "env"]
    if env_keys or len(field_keys) > 1:
        for key in (*field_keys, *env_keys):
            removed = values.pop(key)
            del removed
        message = (
            _CONFLICTING_PASSWORD_ALIASES
            if len(field_keys) + len(env_keys) > 1
            else _UNSUPPORTED_PASSWORD_ALIAS
        )
        raise _password_input_error(message)
    if len(field_keys) == 1 and field_keys[0] != _PASSWORD_FIELD:
        values[_PASSWORD_FIELD] = values.pop(field_keys[0])
    _seal_password_value(values)


def _seal_password_value(values: dict[str, Any]) -> None:
    """Replace an init password with SecretStr before settings sources run."""
    if _PASSWORD_FIELD not in values or values[_PASSWORD_FIELD] is None:
        return
    raw = values.pop(_PASSWORD_FIELD)
    failure: str | None = None
    try:
        sealed = _coerce_password(raw)
    except ValueError as exc:
        sealed = None
        if exc.args and isinstance(exc.args[0], str):
            failure = exc.args[0]
        else:
            failure = _PASSWORD_TYPE
    finally:
        del raw
    if failure is not None:
        raise _password_input_error(failure)
    values[_PASSWORD_FIELD] = sealed


def _file_path_text(value: object) -> str:
    """Return a file path string without formatting other objects."""
    if isinstance(value, str):
        return value
    if isinstance(value, os.PathLike):
        text = os.fspath(value)
        if isinstance(text, str):
            return text
    raise ValueError("migration password file path must be a string")


def _password_line(text: str) -> tuple[str | None, str | None]:
    """Remove one terminal LF or CRLF, or return a content error."""
    if "\x00" in text:
        return None, "migration password must not contain a NUL character"
    if text.endswith("\r\n"):
        body = text[:-2]
    elif text.endswith("\n"):
        body = text[:-1]
    else:
        body = text
    if any(mark in body for mark in _LINE_BREAKS):
        return None, "migration password file must contain a single line"
    if body.strip() == "":
        return None, "migration password must not be empty or whitespace-only"
    return body, None


def _read_migration_password_file(path: str) -> str:
    """Read one literal UTF-8 password line.

    Only a final LF or CRLF is removed. The password is not stripped, and
    exceptions from this function do not include file contents.
    """
    if "\x00" in path:
        raise ValueError("migration password file path must not contain a NUL character")
    if path.strip() == "":
        raise ValueError("migration password file path must not be empty")
    try:
        payload = Path(path).read_bytes()
    except FileNotFoundError:
        raise ValueError(f"migration password file does not exist: {path}") from None
    except IsADirectoryError:
        raise ValueError(f"migration password file is not a file: {path}") from None
    except OSError:
        raise ValueError(f"migration password file is not readable: {path}") from None
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"migration password file is not valid UTF-8: {path}") from None
    finally:
        del payload
    body, problem = _password_line(text)
    del text
    if problem is not None or body is None:
        raise ValueError(problem or "migration password file must contain a single line")
    return body


def _password_in_location(loc: tuple[Any, ...]) -> bool:
    return any(_password_alias_kind(part) is not None for part in loc)


def _reportable_input(loc: tuple[Any, ...], value: Any) -> bool:
    """Keep scalar diagnostics that are not the migration password."""
    if not loc or _password_in_location(loc):
        return False
    return isinstance(value, (str, int, float, bool))


def _reportable_context(ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Copy error context that cannot carry a submitted password."""
    safe: dict[str, Any] = {}
    for key, value in ctx.items():
        if isinstance(value, BaseException):
            if len(value.args) == 1 and isinstance(value.args[0], str):
                safe[key] = value.args[0]
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe[key] = value
    return safe


def _validation_error_without_sensitive_input(exc: ValidationError) -> ValidationError:
    """Rebuild a validation error with credential inputs left out.

    ``hide_input_in_errors`` changes printed errors only. ``errors()`` and
    ``json()`` still include each submitted input. Password inputs and any
    non-scalar input, including a missing-field mapping, are omitted.
    """
    line_errors: list[InitErrorDetails] = []
    for detail in exc.errors():
        loc = tuple(detail.get("loc", ()))
        reportable = "input" in detail and _reportable_input(loc, detail["input"])
        item: InitErrorDetails = {
            "type": detail["type"],
            "loc": loc,
            "input": detail["input"] if reportable else None,
        }
        ctx = detail.get("ctx")
        if isinstance(ctx, Mapping):
            safe_ctx = _reportable_context(ctx)
            if safe_ctx:
                item["ctx"] = safe_ctx
        line_errors.append(item)
    return ValidationError.from_exception_data(
        exc.title,
        line_errors,
        hide_input=True,
    )


class _LiteralMigrationDotEnvSource(DotEnvSettingsSource):
    """Read the migration dotenv file without expanding ``${...}``."""

    def _read_env_file(self, file_path: Path) -> Mapping[str, str | None]:
        encoding = self.env_file_encoding if self.env_file_encoding is not None else "utf-8"
        file_vars = dotenv_values(file_path, encoding=encoding, interpolate=False)
        unrecognized = _unrecognized_migration_keys(file_vars, self.settings_cls)
        if unrecognized:
            del file_vars
            names = ", ".join(sorted(unrecognized))
            raise SettingsError(f"unrecognized migration setting: {names}")
        ignore_empty = self.env_ignore_empty
        parsed = parse_env_vars(
            file_vars,
            bool(self.case_sensitive),
            False if ignore_empty is None else bool(ignore_empty),
            self.env_parse_none_str,
        )
        del file_vars
        return parsed

    def __call__(self) -> dict[str, Any]:
        loaded = super().__call__()
        if _PASSWORD_FIELD in loaded and loaded[_PASSWORD_FIELD] is not None:
            loaded[_PASSWORD_FIELD] = _coerce_password(loaded[_PASSWORD_FIELD])
        return loaded


def _migration_dotenv_file() -> _MigrationEnvFile:
    """Return the migration dotenv path requested by this constructor call."""
    requested = _requested_env_file.get()
    if isinstance(requested, _DefaultEnvFile):
        return MIGRATION_ENV_FILE
    return requested


class _SealedEnvSource(PydanticBaseSettingsSource):
    """Load environment settings and wrap the migration password immediately."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        env_settings: PydanticBaseSettingsSource,
    ) -> None:
        super().__init__(settings_cls)
        self._env_settings = env_settings

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, "", False

    def __call__(self) -> dict[str, Any]:
        self._env_settings._set_current_state(self._current_state)
        self._env_settings._set_settings_sources_data(self._settings_sources_data)
        loaded = self._env_settings()
        if _PASSWORD_FIELD in loaded and loaded[_PASSWORD_FIELD] is not None:
            loaded[_PASSWORD_FIELD] = _coerce_password(loaded[_PASSWORD_FIELD])
        return loaded


class _ApplicationDatabaseLocationSource(PydanticBaseSettingsSource):
    """Read host, port, and database name from the application dotenv file.

    Application credentials in that file are not loaded.
    """

    def __init__(self, settings_cls: type[BaseSettings], *, enabled: bool) -> None:
        super().__init__(settings_cls)
        self._enabled = enabled

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, "", False

    def __call__(self) -> dict[str, Any]:
        if not self._enabled:
            return {}
        loaded: Mapping[str, Any] = DotEnvSettingsSource(
            self.settings_cls,
            env_file=APPLICATION_ENV_FILE,
            dotenv_filtering="only_existing",
        )()
        return {key: value for key, value in loaded.items() if key in _LOCATION_FIELDS}


class MigrationSettings(BaseSettings):
    """Connection settings for one Alembic process.

    A missing `.env.migration` is ignored. Credentials may instead come from
    the environment or from `migration_db_password_file`. `_env_file=None`
    skips both dotenv files. `model_validate()` uses this constructor, so it
    reads those sources too. Validation errors omit credential inputs.
    """

    db_host: str
    db_port: Annotated[int, Field(ge=1, le=65535)] | None = None
    db_name: str
    migration_db_user: str
    migration_db_password: SecretStr
    migration_db_password_file: str | None = None

    model_config = SettingsConfigDict(
        env_prefix="MARKETPLACE_",
        env_file=None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        dotenv_filtering="only_existing",
        frozen=True,
        hide_input_in_errors=True,
    )

    def __init__(self, **values: Any) -> None:
        """Load settings without putting the password in source diagnostics."""
        requested_env_file = values.pop("_env_file", _DEFAULT_ENV_FILE)
        token = _requested_env_file.set(requested_env_file)
        cleaned: ValidationError | None = None
        try:
            try:
                _prepare_constructor_password(values)
                super().__init__(_env_file=None, **values)
            except ValidationError as exc:
                cleaned = _validation_error_without_sensitive_input(exc)
        finally:
            _requested_env_file.reset(token)
            del values
        if cleaned is not None:
            raise cleaned

    @classmethod
    def model_validate(cls, obj: Any, *args: Any, **kwargs: Any) -> "MigrationSettings":
        """Load settings through the constructor and omit credential inputs.

        Pydantic calls this model's ``__init__`` from ``model_validate()``,
        so the mapping is constructor input. The environment and dotenv
        files are read, and an explicit mapping value wins.
        """
        try:
            return super().model_validate(obj, *args, **kwargs)
        except ValidationError as exc:
            cleaned = _validation_error_without_sensitive_input(exc)
        del obj
        raise cleaned

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Prefer constructor, then environment, then migration file, then .env location.

        The built-in dotenv source is not used. This method reads
        `.env.migration` once, with variable expansion disabled.
        """
        del file_secret_settings
        if not isinstance(dotenv_settings, DotEnvSettingsSource):
            return (init_settings, env_settings, dotenv_settings)
        migration_file = _migration_dotenv_file()
        return (
            init_settings,
            _SealedEnvSource(settings_cls, env_settings),
            _LiteralMigrationDotEnvSource(
                settings_cls,
                env_file=migration_file,
                env_file_encoding=dotenv_settings.env_file_encoding,
                dotenv_filtering=dotenv_settings.dotenv_filtering,
                case_sensitive=dotenv_settings.case_sensitive,
                env_prefix=dotenv_settings.env_prefix,
                env_prefix_target=dotenv_settings.env_prefix_target,
                env_nested_delimiter=dotenv_settings.env_nested_delimiter,
                env_nested_max_split=dotenv_settings.env_nested_max_split,
                env_ignore_empty=dotenv_settings.env_ignore_empty,
                env_parse_none_str=dotenv_settings.env_parse_none_str,
                env_parse_enums=dotenv_settings.env_parse_enums,
                env_file_depth=dotenv_settings.env_file_depth,
                _init_state=dotenv_settings._init_state,
            ),
            _ApplicationDatabaseLocationSource(
                settings_cls,
                enabled=migration_file is not None,
            ),
        )

    @model_validator(mode="before")
    @classmethod
    def resolve_password_source(cls, data: Any) -> Any:
        """Load a password file, or reject both password sources."""
        if not isinstance(data, dict):
            return data
        password = data.get(_PASSWORD_FIELD, _MISSING)
        file_value = data.get(_PASSWORD_FILE_FIELD, _MISSING)
        has_password = password is not _MISSING and password is not None
        has_file = file_value is not _MISSING and file_value is not None
        if has_password and has_file:
            raise ValueError(_AMBIGUOUS_PASSWORD)
        resolved = dict(data)
        if has_password and not isinstance(password, SecretStr):
            resolved[_PASSWORD_FIELD] = _coerce_password(password)
        if has_file:
            path = _file_path_text(file_value)
            resolved[_PASSWORD_FILE_FIELD] = path
            if not has_password:
                resolved[_PASSWORD_FIELD] = SecretStr(_read_migration_password_file(path))
        return resolved

    @field_validator("db_host", "db_name", "migration_db_user")
    @classmethod
    def reject_blank_database_text(cls, value: str) -> str:
        """Reject blank database identifiers without changing other values."""
        return _reject_blank_or_nul(value)

    @field_validator(_PASSWORD_FIELD)
    @classmethod
    def reject_blank_migration_password(cls, value: SecretStr) -> SecretStr:
        """Reject a blank password without copying it into the error."""
        _reject_blank_or_nul(value.get_secret_value())
        return value

    @property
    def effective_db_port(self) -> int:
        """Return the configured port, or 5432 when the port is omitted."""
        if self.db_port is None:
            return DEFAULT_DATABASE_PORT
        return self.db_port


def build_migration_url(settings: MigrationSettings) -> URL:
    """Build a migration URL without rendering the password into a string."""
    return URL.create(
        drivername=DRIVER_NAME,
        username=settings.migration_db_user,
        password=settings.migration_db_password.get_secret_value(),
        host=settings.db_host,
        port=settings.effective_db_port,
        database=settings.db_name,
    )


def build_offline_database_url() -> URL:
    """Return a credential-free PostgreSQL URL for SQL script generation.

    Offline generation needs a dialect. It does not open a connection.
    """
    return URL.create(DRIVER_NAME)


# Alembic deletes the connection's current schema from the reflected schema
# set and passes None to include_name. SQLAlchemy then stores tables in that
# schema with schema=None. A role or database search_path that starts with
# marketplace hides marketplace tables from the schema filter and skips the
# version-table exclusion, because that exclusion compares the reflected
# schema name with "marketplace". This startup option runs before
# dialect.initialize reads current_schema(). It is session-only. It does not
# change the role, the database, or the FastAPI engine.
MIGRATION_SESSION_SEARCH_PATH = "public"
MIGRATION_CONNECT_OPTIONS = f"-csearch_path={MIGRATION_SESSION_SEARCH_PATH}"


def create_migration_engine(settings: MigrationSettings) -> Engine:
    """Create a short-lived engine for one Alembic command.

    This is not the FastAPI engine. NullPool does not keep connections
    after the migration command closes them. The connection options pin
    search_path before PostgreSQL reports the default schema.
    """
    return create_engine(
        build_migration_url(settings),
        poolclass=NullPool,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": MIGRATION_CONNECT_OPTIONS,
        },
        echo=False,
        hide_parameters=True,
    )
