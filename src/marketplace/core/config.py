"""Typed runtime configuration for one marketplace process."""

from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DATABASE_PORT = 5432


def _reject_blank_or_nul(value: str) -> str:
    """Reject a blank or NUL value and preserve every other character."""
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    if value.strip() == "":
        raise ValueError("must not be empty or whitespace-only")
    return value


class Settings(BaseSettings):
    """Configuration for one marketplace process."""

    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    db_host: str | None = None
    db_port: Annotated[int, Field(ge=1, le=65535)] | None = None
    db_name: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_prefix="MARKETPLACE_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )

    @field_validator("db_host", "db_name", "db_user")
    @classmethod
    def reject_blank_database_text(cls, value: str | None) -> str | None:
        """Reject blank database identifiers without changing other values."""
        if value is None:
            return None
        return _reject_blank_or_nul(value)

    @field_validator("db_password")
    @classmethod
    def reject_blank_database_password(
        cls,
        value: SecretStr | None,
    ) -> SecretStr | None:
        """Reject a blank password without copying it into the error."""
        if value is None:
            return None
        _reject_blank_or_nul(value.get_secret_value())
        return value

    @model_validator(mode="after")
    def reject_debug_in_production(self) -> Self:
        """Refuse a production process that would run with debug enabled."""
        if self.environment == "production" and self.debug:
            raise ValueError("debug must be false when environment is production")
        return self

    @model_validator(mode="after")
    def reject_partial_database_configuration(self) -> Self:
        """Reject a production or partial database configuration.

        The port remains optional once host, name, user, and password are set.
        """
        supplied = any(
            getattr(self, name) is not None
            for name in ("db_host", "db_port", "db_name", "db_user", "db_password")
        )
        complete = all(
            getattr(self, name) is not None
            for name in ("db_host", "db_name", "db_user", "db_password")
        )
        if self.environment == "production" and not complete:
            raise ValueError(
                "production requires complete database configuration: "
                "db_host, db_name, db_user, and db_password"
            )
        if supplied and not complete:
            raise ValueError(
                "database configuration must include db_host, db_name, "
                "db_user, and db_password when any database setting is provided"
            )
        return self

    @property
    def database_configured(self) -> bool:
        """Return whether an engine can be constructed for this process."""
        return (
            self.db_host is not None
            and self.db_name is not None
            and self.db_user is not None
            and self.db_password is not None
        )

    @property
    def effective_db_port(self) -> int | None:
        """Return the configured port, or 5432 when a complete configuration omits it."""
        if not self.database_configured:
            return None
        if self.db_port is None:
            return DEFAULT_DATABASE_PORT
        return self.db_port

    @property
    def docs_enabled(self) -> bool:
        """Return whether generated API documentation routes are served."""
        return self.environment in ("development", "test")
