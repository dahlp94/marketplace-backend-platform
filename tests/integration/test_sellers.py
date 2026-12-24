"""Opt-in seller persistence checks against disposable PostgreSQL.

Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run them. These tests reuse the
disposable migration helpers and do not touch the persistent development
database.
"""

import os
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from test_migration_postgres import (
    _OWNED,
    CUSTOMERS,
    HEAD,
    IMAGE,
    REPO,
    _alembic,
    _alembic_env,
    _assert_boundary,
    _assert_rejected,
    _local_sql,
    _network,
    _published_port,
    _require_ok,
    _start_postgres,
    _wait_ready,
)

from marketplace.core.config import Settings
from marketplace.core.database import create_database_engine, create_session_factory
from marketplace.customers.models import Customer
from marketplace.db.base import register_models
from marketplace.main import create_app
from marketplace.sellers.models import Seller
from marketplace.sellers.router import (
    DUPLICATE_EMAIL_DETAIL,
    SELLER_NOT_FOUND_DETAIL,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("MARKETPLACE_RUN_DB_INTEGRATION") != "1",
    reason=(
        "Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run disposable PostgreSQL "
        "integration tests."
    ),
)


@pytest.fixture(autouse=True)
def _remove_owned_resources():
    yield
    for kind, name in reversed(_OWNED):
        if kind == "container":
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        elif kind == "volume":
            subprocess.run(["docker", "volume", "rm", "-f", name], capture_output=True, check=False)
        elif kind == "network":
            subprocess.run(["docker", "network", "rm", name], capture_output=True, check=False)
    _OWNED.clear()


@pytest.fixture(scope="module")
def api_image() -> str:
    result = subprocess.run(
        ["docker", "image", "inspect", IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            "Build marketplace-backend-platform:local before running integration tests."
        )
    return IMAGE


def _sqlstate(error: BaseException) -> str | None:
    current: BaseException | None = error
    while current is not None:
        state = getattr(current, "sqlstate", None)
        if isinstance(state, str):
            return state
        current = current.__cause__ or current.__context__
    orig = getattr(error, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return state if isinstance(state, str) else None


def _constraint_name(error: BaseException) -> str | None:
    orig = getattr(error, "orig", error)
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None)
    return name if isinstance(name, str) else None


def _app_settings(port: str, password: str) -> Settings:
    return Settings(
        environment="test",
        db_host="127.0.0.1",
        db_port=int(port),
        db_name="marketplace",
        db_user="marketplace_app",
        db_password=password,
        _env_file=None,
    )


def _admin_execute(port: str, password: str, sql: str, params: tuple[object, ...] = ()) -> None:
    with psycopg.connect(
        host="127.0.0.1",
        port=int(port),
        dbname="marketplace",
        user="marketplace_admin",
        password=password,
        connect_timeout=5,
    ) as connection:
        connection.execute(sql, params)
        connection.commit()


def test_seller_persistence_constraints_privileges_and_migrations(api_image: str) -> None:
    del api_image
    register_models()
    admin_password = "admin-seller-persistence"
    app_password = "app-seller-persistence"
    migration_password = "seller-migration-password"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    port = _published_port(container, hidden)
    with tempfile.TemporaryDirectory() as raw_directory:
        work = Path(raw_directory)
        env = _alembic_env("127.0.0.1", port, migration_password)
        config = REPO / "pyproject.toml"
        upgraded = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert upgraded.returncode == 0, upgraded.stderr
        current = _require_ok(
            _alembic(["current"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert HEAD in current
        checked = _require_ok(
            _alembic(["check"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert "No new upgrade operations detected." in checked
        _assert_boundary(container, hidden, "ok")
        assert _local_sql(
            container,
            """
            SELECT owner_role.rolname
            FROM pg_class relation
            JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
            JOIN pg_roles owner_role ON owner_role.oid = relation.relowner
            WHERE namespace.nspname = 'marketplace'
              AND relation.relname = 'sellers';
            """,
            hidden,
        ) == "marketplace_migrator"
        privileges = _local_sql(
            container,
            """
            SELECT has_table_privilege('marketplace_app', 'marketplace.sellers', 'SELECT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'INSERT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'UPDATE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'DELETE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'TRUNCATE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'REFERENCES')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'TRIGGER')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.alembic_version', 'SELECT');
            """,
            hidden,
        )
        assert privileges == "true true false false false false false false"
        _assert_rejected(
            network,
            "marketplace_app",
            app_password,
            "UPDATE marketplace.sellers SET business_name = 'Other'",
            hidden,
        )
        _assert_rejected(
            network,
            "marketplace_app",
            app_password,
            "DELETE FROM marketplace.sellers",
            hidden,
        )

        engine = create_database_engine(_app_settings(port, app_password))
        factory = create_session_factory(engine)
        try:
            with factory() as session:
                seller = Seller(
                    business_name="Café Müller",
                    email="  Sales@Northwind.Example\t",
                )
                session.add(seller)
                session.commit()
                seller_id = seller.id
                created_at = seller.created_at
            assert isinstance(seller_id, uuid.UUID)
            assert isinstance(created_at, datetime)
            assert created_at.tzinfo is not None

            with factory() as fresh:
                loaded = fresh.get(Seller, seller_id)
                assert loaded is not None
                assert loaded.business_name == "Café Müller"
                assert loaded.email == "sales@northwind.example"
                assert loaded.created_at.tzinfo is not None

            with factory() as session:
                session.add(
                    Seller(
                        business_name="Northwind Traders",
                        email="sales@northwind.example",
                    )
                )
                with pytest.raises(IntegrityError) as duplicate:
                    session.commit()
                assert _sqlstate(duplicate.value) == "23505"
                assert _constraint_name(duplicate.value) == "uq_sellers_email"
                session.rollback()
                recovered = session.get(Seller, seller_id)
                assert recovered is not None
                session.add(
                    Seller(
                        business_name="Café Müller",
                        email="orders@northwind.example",
                    )
                )
                session.commit()
                assert session.scalar(
                    select(Seller).where(Seller.email == "orders@northwind.example")
                )

            with factory() as session:
                session.add(
                    Customer(
                        first_name="Ada",
                        last_name="Lovelace",
                        email="sales@northwind.example",
                    )
                )
                session.commit()
                shared = session.scalar(
                    select(Customer).where(Customer.email == "sales@northwind.example")
                )
                assert shared is not None

            with engine.connect() as connection:
                selected = connection.execute(
                    text("SELECT email FROM marketplace.sellers WHERE id = :id"),
                    {"id": seller_id},
                ).scalar_one()
                assert selected == "sales@northwind.example"
                connection.execute(
                    text(
                        """
                        INSERT INTO marketplace.sellers (business_name, email)
                        VALUES ('Contoso', 'sales@contoso.example')
                        """
                    )
                )
                connection.commit()
        finally:
            engine.dispose()

        rejected_cases = (
            (
                "INSERT INTO marketplace.sellers (business_name, email) "
                "VALUES ('Northwind', 'Sales@Example.COM')",
                "23514",
                "ck_sellers_email_canonical",
            ),
            (
                "INSERT INTO marketplace.sellers (business_name, email) "
                "VALUES ('Northwind', ' sales@example.com ')",
                "23514",
                "ck_sellers_email_canonical",
            ),
            (
                "INSERT INTO marketplace.sellers (business_name, email) "
                "VALUES ('Northwind', 'josé@example.com')",
                "23514",
                "ck_sellers_email_canonical",
            ),
            (
                "INSERT INTO marketplace.sellers (business_name, email) "
                "VALUES ('Northwind', E' \\t ')",
                "23514",
                None,
            ),
            (
                "INSERT INTO marketplace.sellers (business_name, email) "
                "VALUES (E' \\t ', 'blank.name@example.com')",
                "23514",
                "ck_sellers_business_name_not_blank",
            ),
            (
                "INSERT INTO marketplace.sellers (email) "
                "VALUES ('missing.name@example.com')",
                "23502",
                None,
            ),
        )
        for statement, sqlstate, constraint in rejected_cases:
            with pytest.raises(psycopg.Error) as failure:
                _admin_execute(port, admin_password, statement)
            assert _sqlstate(failure.value) == sqlstate
            if constraint is not None:
                assert _constraint_name(failure.value) == constraint


def test_seller_http_creation_retrieval_and_duplicate_email(api_image: str) -> None:
    del api_image
    admin_password = "admin-seller-http"
    app_password = "app-seller-http"
    migration_password = "seller-http-migration"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    port = _published_port(container, hidden)
    with tempfile.TemporaryDirectory() as raw_directory:
        work = Path(raw_directory)
        env = _alembic_env("127.0.0.1", port, migration_password)
        upgraded = _alembic(
            ["upgrade", "head"],
            config=REPO / "pyproject.toml",
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert upgraded.returncode == 0, upgraded.stderr

        application = create_app(_app_settings(port, app_password))
        with TestClient(application) as client:
            created = client.post(
                "/api/v1/sellers",
                json={
                    "business_name": "  Café Müller  ",
                    "email": "  Sales@Northwind.Example\t",
                },
            )
            assert created.status_code == 201
            body = created.json()
            seller_id = uuid.UUID(body["id"])
            created_at = datetime.fromisoformat(body["created_at"])
            assert created_at.tzinfo is not None
            assert body["business_name"] == "Café Müller"
            assert body["email"] == "sales@northwind.example"

            fetched = client.get(f"/api/v1/sellers/{seller_id}")
            assert fetched.status_code == 200
            assert fetched.json() == body

            duplicate = client.post(
                "/api/v1/sellers",
                json={
                    "business_name": "Northwind Outlet",
                    "email": "  SALES@NORTHWIND.EXAMPLE  ",
                },
            )
            assert duplicate.status_code == 409
            assert duplicate.json() == {"detail": DUPLICATE_EMAIL_DETAIL}

            subsequent = client.post(
                "/api/v1/sellers",
                json={
                    "business_name": "Café Müller",
                    "email": "orders@northwind.example",
                },
            )
            assert subsequent.status_code == 201
            assert subsequent.json()["email"] == "orders@northwind.example"

            missing = client.get(f"/api/v1/sellers/{uuid.uuid4()}")
            assert missing.status_code == 404
            assert missing.json() == {"detail": SELLER_NOT_FOUND_DETAIL}

        engine = create_database_engine(_app_settings(port, app_password))
        factory = create_session_factory(engine)
        try:
            with factory() as session:
                stored = session.get(Seller, seller_id)
                assert stored is not None
                assert stored.email == "sales@northwind.example"
                assert stored.business_name == "Café Müller"
                emails = set(session.scalars(select(Seller.email)))
                assert emails == {
                    "sales@northwind.example",
                    "orders@northwind.example",
                }
                current_user = session.execute(text("SELECT current_user")).scalar_one()
                assert current_user == "marketplace_app"
        finally:
            engine.dispose()


def test_seller_migration_preserves_existing_customers(api_image: str) -> None:
    del api_image
    admin_password = "admin-seller-preservation"
    app_password = "app-seller-preservation"
    migration_password = "seller-preservation-migration"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    port = _published_port(container, hidden)
    customer_id = uuid.uuid4()
    with tempfile.TemporaryDirectory() as raw_directory:
        work = Path(raw_directory)
        env = _alembic_env("127.0.0.1", port, migration_password)
        config = REPO / "pyproject.toml"
        customers_upgrade = _alembic(
            ["upgrade", CUSTOMERS],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert customers_upgrade.returncode == 0, customers_upgrade.stderr
        _admin_execute(
            port,
            admin_password,
            """
            INSERT INTO marketplace.customers (id, first_name, last_name, email)
            VALUES (%s, 'Ada', 'Lovelace', 'ada.lovelace@example.com')
            """,
            (customer_id,),
        )
        sellers_upgrade = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert sellers_upgrade.returncode == 0, sellers_upgrade.stderr
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.sellers') IS NOT NULL;",
            hidden,
        ) == "t"
        downgraded = _alembic(
            ["downgrade", CUSTOMERS],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert downgraded.returncode == 0, downgraded.stderr
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.sellers') IS NULL;",
            hidden,
        ) == "t"
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.customers') IS NOT NULL;",
            hidden,
        ) == "t"
        preserved = _local_sql(
            container,
            f"""
            SELECT id::text || ' ' || first_name || ' ' || last_name || ' ' || email
            FROM marketplace.customers
            WHERE id = '{customer_id}';
            """,
            hidden,
        )
        assert preserved == (
            f"{customer_id} Ada Lovelace ada.lovelace@example.com"
        )
        assert _local_sql(
            container,
            "SELECT version_num FROM marketplace.alembic_version;",
            hidden,
        ) == CUSTOMERS
