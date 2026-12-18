"""Alembic context options and the online migration connection."""

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Protocol

from sqlalchemy.engine import Connection

from marketplace.core.migration_config import (
    MigrationSettings,
    create_migration_engine,
)
from marketplace.db.base import MARKETPLACE_SCHEMA, Base, register_models

VERSION_TABLE = "alembic_version"


class _MigrationContext(Protocol):
    def configure(self, **kwargs: object) -> None:
        """Configure the Alembic migration context."""

    def begin_transaction(self) -> AbstractContextManager[object]:
        """Return Alembic's transaction around the migration run."""

    def run_migrations(self) -> None:
        """Apply the selected revisions."""


def include_name(
    name: str | None,
    type_: str,
    parent_names: Mapping[str, str | None],
) -> bool:
    """Keep autogenerate reflection inside the marketplace schema.

    Alembic passes None for the connection default schema. The migration
    engine pins that default to public before schema discovery, so None is
    public and marketplace keeps its explicit name. Treating None as
    marketplace would also let the version table through: Alembic drops it
    only when the reflected schema name equals version_table_schema.
    """
    if type_ == "schema":
        return name == MARKETPLACE_SCHEMA
    return parent_names.get("schema_name") == MARKETPLACE_SCHEMA


def _object_schema(obj: object) -> str | None:
    schema = getattr(obj, "schema", None)
    if isinstance(schema, str):
        return schema
    table = getattr(obj, "table", None)
    table_schema = getattr(table, "schema", None)
    if isinstance(table_schema, str):
        return table_schema
    return None


def include_object(
    obj: object,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: object | None,
) -> bool:
    """Drop autogenerate objects that are not in the marketplace schema."""
    del name, type_, reflected, compare_to
    return _object_schema(obj) == MARKETPLACE_SCHEMA


def migration_context_options() -> dict[str, object]:
    """Return Alembic context options shared by online and offline runs."""
    register_models()
    return {
        "target_metadata": Base.metadata,
        "version_table": VERSION_TABLE,
        "version_table_schema": MARKETPLACE_SCHEMA,
        "include_schemas": True,
        "include_name": include_name,
        "include_object": include_object,
        "transactional_ddl": True,
    }


def run_online_migrations(migration_context: _MigrationContext) -> None:
    """Run online migrations and dispose the engine on every exit path.

    Alembic's begin_transaction wraps the run. This function does not add
    another transaction policy. The connection context manager closes the
    connection before the engine is disposed.
    """
    engine = create_migration_engine(MigrationSettings())
    try:
        with engine.connect() as connection:
            _configure_and_run(migration_context, connection)
    finally:
        engine.dispose()


def _configure_and_run(
    migration_context: _MigrationContext,
    connection: Connection,
) -> None:
    migration_context.configure(
        connection=connection,
        **migration_context_options(),
    )
    with migration_context.begin_transaction():
        migration_context.run_migrations()
