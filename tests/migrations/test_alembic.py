"""Alembic configuration, revision history, and offline SQL generation."""

import inspect
from contextlib import nullcontext
from importlib.resources import files
from io import StringIO
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Column, Integer, MetaData, Table

from marketplace.db.base import MARKETPLACE_SCHEMA, Base
from marketplace.migrations.runtime import (
    VERSION_TABLE,
    include_name,
    include_object,
    migration_context_options,
    run_online_migrations,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BASELINE_REVISION = "f79ba87e0579"
_CUSTOMERS_REVISION = "b7e4c19a2d80"
_SELLERS_REVISION = "c8a3f17e4b20"
_PRODUCTS_REVISION = "c4990db767cd"
_OFFLINE_SENTINEL = "offline-migration-sentinel"
_APP_SENTINEL = "offline-application-sentinel"


def _config() -> Config:
    return Config(toml_file=str(_REPO_ROOT / "pyproject.toml"))


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(_config())


def test_pyproject_points_at_the_package_and_stores_no_url() -> None:
    text = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    assert 'script_location = "marketplace:migrations"' in text
    assert "sqlalchemy.url" not in text
    assert not (_REPO_ROOT / "alembic.ini").exists()
    assert _config().get_alembic_option("script_location") == "marketplace:migrations"
    assert _config().get_alembic_option("sqlalchemy.url") is None


def test_installed_package_contains_the_migration_environment() -> None:
    package = files("marketplace.migrations")

    assert package.joinpath("env.py").is_file()
    assert package.joinpath("script.py.mako").is_file()
    assert package.joinpath("runtime.py").is_file()
    assert package.joinpath("versions").joinpath(
        f"{_BASELINE_REVISION}_establish_marketplace_migration_history.py"
    ).is_file()
    assert package.joinpath("versions").joinpath(
        f"{_CUSTOMERS_REVISION}_create_customers_table.py"
    ).is_file()
    assert package.joinpath("versions").joinpath(
        f"{_SELLERS_REVISION}_create_sellers_table.py"
    ).is_file()
    assert package.joinpath("versions").joinpath(
        f"{_PRODUCTS_REVISION}_create_products_table.py"
    ).is_file()


def test_history_keeps_the_empty_baseline_under_the_products_head() -> None:
    script = _script()
    revisions = {revision.revision: revision for revision in script.walk_revisions()}

    assert script.get_heads() == [_PRODUCTS_REVISION]
    assert set(revisions) == {
        _BASELINE_REVISION,
        _CUSTOMERS_REVISION,
        _SELLERS_REVISION,
        _PRODUCTS_REVISION,
    }

    baseline = revisions[_BASELINE_REVISION]
    assert baseline.down_revision is None
    upgrade_source = inspect.getsource(baseline.module.upgrade)
    downgrade_source = inspect.getsource(baseline.module.downgrade)
    file_text = Path(baseline.path).read_text(encoding="utf-8")

    assert upgrade_source.strip().endswith("pass")
    assert downgrade_source.strip().endswith("pass")
    assert "op." not in upgrade_source
    assert "op." not in downgrade_source
    assert "create_table" not in file_text
    assert "CreateSchema" not in file_text
    assert "create_role" not in file_text.lower()

    customers = revisions[_CUSTOMERS_REVISION]
    assert customers.down_revision == _BASELINE_REVISION
    customers_source = Path(customers.path).read_text(encoding="utf-8")
    assert "marketplace.customers" in customers_source
    assert "GRANT SELECT, INSERT ON TABLE marketplace.customers TO marketplace_app" in (
        customers_source
    )
    assert "GRANT UPDATE" not in customers_source
    assert "GRANT DELETE" not in customers_source
    assert "Base.metadata" not in customers_source
    assert "create_all" not in customers_source

    sellers = revisions[_SELLERS_REVISION]
    assert sellers.down_revision == _CUSTOMERS_REVISION
    sellers_source = Path(sellers.path).read_text(encoding="utf-8")
    assert "marketplace.sellers" in sellers_source
    assert "GRANT SELECT, INSERT ON TABLE marketplace.sellers TO marketplace_app" in (
        sellers_source
    )
    assert "GRANT UPDATE" not in sellers_source
    assert "GRANT DELETE" not in sellers_source
    assert "GRANT TRUNCATE" not in sellers_source
    assert "GRANT REFERENCES" not in sellers_source
    assert "GRANT TRIGGER" not in sellers_source
    assert "Base.metadata" not in sellers_source
    assert "create_all" not in sellers_source
    assert "marketplace.common" not in sellers_source
    assert "from marketplace.sellers" not in sellers_source
    assert "from marketplace.customers" not in sellers_source
    assert "drop_table(\"customers\"" not in sellers_source

    products = revisions[_PRODUCTS_REVISION]
    assert products.down_revision == _SELLERS_REVISION
    products_source = Path(products.path).read_text(encoding="utf-8")
    assert "marketplace.products" in products_source
    assert "marketplace.sellers.id" in products_source
    assert "GRANT SELECT, INSERT ON TABLE marketplace.products TO marketplace_app" in (
        products_source
    )
    assert "GRANT UPDATE" not in products_source
    assert "GRANT DELETE" not in products_source
    assert "GRANT TRUNCATE" not in products_source
    assert "GRANT REFERENCES" not in products_source
    assert "GRANT TRIGGER" not in products_source
    assert "GRANT SELECT, INSERT ON TABLE marketplace.sellers" not in products_source
    assert "Base.metadata" not in products_source
    assert "create_all" not in products_source
    assert "marketplace.common" not in products_source
    assert "from marketplace.products" not in products_source
    assert "from marketplace.sellers" not in products_source
    assert "from marketplace.customers" not in products_source
    assert "drop_table(\"sellers\"" not in products_source
    assert "drop_table(\"customers\"" not in products_source
    assert "ck_products_name_not_blank" in products_source
    assert "ck_products_price_positive" in products_source
    assert "fk_products_seller_id_sellers" in products_source
    assert "ix_products_seller_id" in products_source
    assert "ondelete=\"RESTRICT\"" in products_source
    assert "Numeric(precision=12, scale=2)" in products_source


def test_context_options_target_the_marketplace_version_table() -> None:
    options = migration_context_options()

    assert options["target_metadata"] is Base.metadata
    assert options["version_table"] == VERSION_TABLE == "alembic_version"
    assert options["version_table_schema"] == MARKETPLACE_SCHEMA
    assert options["include_schemas"] is True
    assert options["include_name"] is include_name
    assert options["include_object"] is include_object
    assert options["transactional_ddl"] is True
    assert "transaction_per_migration" not in options
    assert "marketplace.customers" in Base.metadata.tables
    assert "marketplace.sellers" in Base.metadata.tables
    assert "marketplace.products" in Base.metadata.tables


@pytest.mark.parametrize(
    ("name", "type_", "parent_names", "included"),
    [
        ("marketplace", "schema", {}, True),
        (None, "schema", {}, False),
        ("public", "schema", {}, False),
        ("information_schema", "schema", {}, False),
        ("pg_catalog", "schema", {}, False),
        ("orders", "table", {"schema_name": "marketplace"}, True),
        ("orders", "table", {"schema_name": "public"}, False),
        ("orders", "table", {"schema_name": None}, False),
        ("id", "column", {"schema_name": "marketplace", "table_name": "orders"}, True),
        ("id", "column", {"schema_name": "public", "table_name": "orders"}, False),
    ],
)
def test_schema_name_filter(
    name: str | None,
    type_: str,
    parent_names: dict[str, str | None],
    included: bool,
) -> None:
    assert include_name(name, type_, parent_names) is included


def test_schema_object_filter_keeps_only_the_marketplace_schema() -> None:
    included = Table(
        "orders",
        MetaData(schema=MARKETPLACE_SCHEMA),
        Column("id", Integer, primary_key=True),
    )
    excluded = Table(
        "orders",
        MetaData(schema="public"),
        Column("id", Integer, primary_key=True),
    )
    unqualified = Table(
        "orders",
        MetaData(),
        Column("id", Integer, primary_key=True),
    )

    assert include_object(included, included.name, "table", False, None) is True
    assert include_object(included.c.id, "id", "column", False, None) is True
    assert include_object(excluded, excluded.name, "table", True, None) is False
    assert include_object(unqualified, unqualified.name, "table", True, None) is False


class _Connection:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def __enter__(self) -> "_Connection":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self._events.append("close")
        return False


class _Engine:
    def __init__(self, events: list[str], *, fail_connect: bool) -> None:
        self._events = events
        self._fail_connect = fail_connect
        self.connection = _Connection(events)

    def connect(self) -> _Connection:
        if self._fail_connect:
            raise RuntimeError("connect failed")
        return self.connection

    def dispose(self) -> None:
        self._events.append("dispose")


class _Context:
    def __init__(self, events: list[str]) -> None:
        self._events = events
        self.options: dict[str, object] = {}

    def configure(self, **kwargs: object) -> None:
        self.options = kwargs

    def begin_transaction(self):
        return nullcontext()

    def run_migrations(self) -> None:
        self._events.append("run")
        raise RuntimeError("migration failed")


def test_online_runner_disposes_the_engine_when_connect_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    engine = _Engine(events, fail_connect=True)
    monkeypatch.setattr("marketplace.migrations.runtime.MigrationSettings", lambda: object())
    monkeypatch.setattr(
        "marketplace.migrations.runtime.create_migration_engine",
        lambda settings: engine,
    )

    with pytest.raises(RuntimeError, match="connect failed"):
        run_online_migrations(_Context(events))

    assert events == ["dispose"]


def test_online_runner_closes_and_disposes_when_migrations_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    engine = _Engine(events, fail_connect=False)
    context = _Context(events)
    monkeypatch.setattr("marketplace.migrations.runtime.MigrationSettings", lambda: object())
    monkeypatch.setattr(
        "marketplace.migrations.runtime.create_migration_engine",
        lambda settings: engine,
    )

    with pytest.raises(RuntimeError, match="migration failed"):
        run_online_migrations(context)

    assert events == ["run", "close", "dispose"]
    assert context.options["version_table"] == "alembic_version"
    assert context.options["version_table_schema"] == MARKETPLACE_SCHEMA
    assert context.options["connection"] is engine.connection


def test_offline_sql_does_not_connect_or_require_credentials(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("offline SQL generation opened a connection")

    def fail_settings(*args: object, **kwargs: object) -> None:
        raise AssertionError("offline SQL generation loaded migration settings")

    def fail_engine(*args: object, **kwargs: object) -> None:
        raise AssertionError("offline SQL generation created an engine")

    monkeypatch.setattr(psycopg, "connect", fail_connect)
    monkeypatch.setattr("marketplace.migrations.runtime.MigrationSettings", fail_settings)
    monkeypatch.setattr("marketplace.migrations.runtime.create_migration_engine", fail_engine)
    monkeypatch.setattr("marketplace.core.migration_config.create_engine", fail_engine)
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_PASSWORD", _OFFLINE_SENTINEL)
    monkeypatch.setenv("MARKETPLACE_DB_PASSWORD", _APP_SENTINEL)
    monkeypatch.setenv("MARKETPLACE_MIGRATION_DB_USER", "marketplace_migrator")

    output = StringIO()
    command.upgrade(
        Config(toml_file=str(_REPO_ROOT / "pyproject.toml"), output_buffer=output),
        "head",
        sql=True,
    )
    captured = capsys.readouterr()
    sql = output.getvalue() + captured.out + captured.err

    assert "CREATE TABLE marketplace.alembic_version" in sql
    assert "CREATE TABLE marketplace.customers" in sql
    assert "CREATE TABLE marketplace.sellers" in sql
    assert "CREATE TABLE marketplace.products" in sql
    for suffix in (
        "first_name_not_blank",
        "last_name_not_blank",
        "email_not_blank",
        "email_canonical",
    ):
        assert f"CONSTRAINT ck_customers_{suffix} CHECK" in sql
    for suffix in (
        "business_name_not_blank",
        "email_not_blank",
        "email_canonical",
    ):
        assert f"CONSTRAINT ck_sellers_{suffix} CHECK" in sql
    assert "CONSTRAINT pk_sellers PRIMARY KEY" in sql
    assert "CONSTRAINT uq_sellers_email UNIQUE" in sql
    assert "CONSTRAINT pk_products PRIMARY KEY" in sql
    assert "CONSTRAINT ck_products_name_not_blank CHECK" in sql
    assert "CONSTRAINT ck_products_price_positive CHECK" in sql
    assert "CONSTRAINT fk_products_seller_id_sellers FOREIGN KEY" in sql
    assert "REFERENCES marketplace.sellers" in sql
    assert "ON DELETE RESTRICT" in sql
    assert "NUMERIC(12, 2)" in sql or "NUMERIC(12,2)" in sql
    assert "ix_products_seller_id" in sql
    assert "GRANT SELECT, INSERT ON TABLE marketplace.customers TO marketplace_app" in sql
    assert "GRANT SELECT, INSERT ON TABLE marketplace.sellers TO marketplace_app" in sql
    assert "GRANT SELECT, INSERT ON TABLE marketplace.products TO marketplace_app" in sql
    assert "GRANT UPDATE" not in sql
    assert "GRANT DELETE" not in sql
    assert _BASELINE_REVISION in sql
    assert _CUSTOMERS_REVISION in sql
    assert _SELLERS_REVISION in sql
    assert _PRODUCTS_REVISION in sql
    assert sql.index(_CUSTOMERS_REVISION) < sql.index(_SELLERS_REVISION)
    assert sql.index(_SELLERS_REVISION) < sql.index(_PRODUCTS_REVISION)
    assert "BEGIN;" in sql or sql.lstrip().startswith("BEGIN")
    assert "COMMIT;" in sql
    assert _OFFLINE_SENTINEL not in sql
    assert _APP_SENTINEL not in sql
    assert "marketplace_migrator" not in sql
    assert sql.lower().count("create table") == 4
