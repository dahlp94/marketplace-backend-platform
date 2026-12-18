"""Alembic migration environment.

Configuration is [tool.alembic] in pyproject.toml. That file is not a
logging configuration, and this environment does not read alembic.ini.
Offline SQL generation does not load migration or application credentials.
"""

from alembic import context

from marketplace.core.migration_config import build_offline_database_url
from marketplace.migrations.runtime import (
    migration_context_options,
    run_online_migrations,
)


def run_migrations_offline() -> None:
    """Emit PostgreSQL SQL without opening a connection."""
    context.configure(
        url=build_offline_database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **migration_context_options(),
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply migrations with a short-lived migration engine."""
    run_online_migrations(context)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
