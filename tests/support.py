"""Helpers for settings that include database configuration."""

from pydantic import SecretStr

from marketplace.core.config import Settings

TEST_DB_PASSWORD = "test-password"


def database_settings_kwargs(**overrides: object) -> dict[str, object]:
    """Return a complete, non-production database configuration."""
    password = overrides.pop("db_password", TEST_DB_PASSWORD)
    values: dict[str, object] = {
        "db_host": "db.example",
        "db_name": "marketplace",
        "db_user": "marketplace_app",
        "db_password": (
            password if isinstance(password, SecretStr) else SecretStr(str(password))
        ),
    }
    values.update(overrides)
    return values


def production_settings(**overrides: object) -> Settings:
    """Build a valid production Settings instance."""
    values: dict[str, object] = {
        "environment": "production",
        "debug": False,
        "_env_file": None,
    }
    values.update(database_settings_kwargs())
    values.update(overrides)
    return Settings(**values)


def production_database_env(**overrides: str) -> dict[str, str]:
    """Return environment variables for a complete production database."""
    values = {
        "MARKETPLACE_DB_HOST": "db.example",
        "MARKETPLACE_DB_NAME": "marketplace",
        "MARKETPLACE_DB_USER": "marketplace_app",
        "MARKETPLACE_DB_PASSWORD": TEST_DB_PASSWORD,
    }
    values.update(overrides)
    return values
