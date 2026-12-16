"""Typed runtime configuration.

Values are resolved by Pydantic Settings in this order: constructor arguments,
operating-system environment variables, the dotenv file, then model defaults.
A relative dotenv path is resolved from the process working directory.
"""

from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for one marketplace process."""

    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False

    model_config = SettingsConfigDict(
        env_prefix="MARKETPLACE_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
    )

    @model_validator(mode="after")
    def reject_debug_in_production(self) -> Self:
        """Refuse a production process that would run with debug enabled."""
        if self.environment == "production" and self.debug:
            raise ValueError("debug must be false when environment is production")
        return self

    @property
    def docs_enabled(self) -> bool:
        """Return whether generated API documentation routes are served."""
        return self.environment in ("development", "test")
