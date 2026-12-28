"""Opt-in product persistence checks against disposable PostgreSQL.

Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run them. These tests reuse the
disposable migration helpers and do not touch the persistent development
database.
"""

import os
import subprocess
import tempfile
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from test_migration_postgres import (
    _OWNED,
    HEAD,
    IMAGE,
    REPO,
    SELLERS,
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
from marketplace.db.base import register_models
from marketplace.main import create_app
from marketplace.products.models import Product
from marketplace.products.router import (
    PRODUCT_NOT_FOUND_DETAIL,
    SELLER_NOT_FOUND_DETAIL,
)
from marketplace.sellers.models import Seller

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


def _admin_fetch(port: str, password: str, sql: str, params: tuple[object, ...] = ()) -> object:
    with psycopg.connect(
        host="127.0.0.1",
        port=int(port),
        dbname="marketplace",
        user="marketplace_admin",
        password=password,
        connect_timeout=5,
    ) as connection:
        row = connection.execute(sql, params).fetchone()
    if row is None:
        raise AssertionError("query returned no row")
    return row[0]


def test_product_persistence_constraints_privileges_and_foreign_keys(api_image: str) -> None:
    del api_image
    register_models()
    admin_password = "admin-product-persistence"
    app_password = "app-product-persistence"
    migration_password = "product-migration-password"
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
              AND relation.relname = 'products';
            """,
            hidden,
        ) == "marketplace_migrator"
        privileges = _local_sql(
            container,
            """
            SELECT has_table_privilege('marketplace_app', 'marketplace.products', 'SELECT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'INSERT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'UPDATE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'DELETE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'TRUNCATE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'REFERENCES')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.products', 'TRIGGER')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.alembic_version', 'SELECT');
            """,
            hidden,
        )
        assert privileges == "true true false false false false false false"
        seller_privileges = _local_sql(
            container,
            """
            SELECT has_table_privilege('marketplace_app', 'marketplace.sellers', 'SELECT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'INSERT')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'UPDATE')
              || ' ' || has_table_privilege('marketplace_app', 'marketplace.sellers', 'DELETE');
            """,
            hidden,
        )
        assert seller_privileges == "true true false false"
        _assert_rejected(
            network,
            "marketplace_app",
            app_password,
            "UPDATE marketplace.products SET name = 'Other'",
            hidden,
        )
        _assert_rejected(
            network,
            "marketplace_app",
            app_password,
            "DELETE FROM marketplace.products",
            hidden,
        )
        assert _local_sql(
            container,
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'marketplace'
              AND tablename = 'products'
              AND indexname = 'ix_products_seller_id';
            """,
            hidden,
        ) == "ix_products_seller_id"
        fk = _local_sql(
            container,
            """
            SELECT confdeltype::text || ' ' || conname::text
            FROM pg_constraint
            WHERE conname = 'fk_products_seller_id_sellers';
            """,
            hidden,
        )
        assert fk == "r fk_products_seller_id_sellers"

        engine = create_database_engine(_app_settings(port, app_password))
        factory = create_session_factory(engine)
        try:
            with factory() as session:
                seller = Seller(
                    business_name="Northwind Traders",
                    email="sales@northwind.example",
                )
                session.add(seller)
                session.flush()
                seller_id = seller.id
                product = Product(
                    seller_id=seller_id,
                    name="Taza de café",
                    price=Decimal("19.90"),
                )
                session.add(product)
                session.commit()
                product_id = product.id
                created_at = product.created_at
            assert isinstance(product_id, uuid.UUID)
            assert isinstance(created_at, datetime)
            assert created_at.tzinfo is not None

            with factory() as fresh:
                loaded = fresh.get(Product, product_id)
                assert loaded is not None
                assert loaded.seller_id == seller_id
                assert loaded.name == "Taza de café"
                assert loaded.price == Decimal("19.90")
                assert isinstance(loaded.price, Decimal)
                assert loaded.created_at.tzinfo is not None

            with factory() as session:
                session.add(
                    Product(
                        seller_id=seller_id,
                        name="Minimum Price",
                        price=Decimal("0.01"),
                    )
                )
                session.add(
                    Product(
                        seller_id=seller_id,
                        name="Taza de café",
                        price=Decimal("9999999999.99"),
                    )
                )
                session.commit()
                names = list(session.scalars(select(Product.name)))
                assert names.count("Taza de café") == 2

            with factory() as session:
                session.add(
                    Product(
                        seller_id=uuid.uuid4(),
                        name="Orphan",
                        price=Decimal("1.00"),
                    )
                )
                with pytest.raises(IntegrityError) as missing_seller:
                    session.commit()
                assert _sqlstate(missing_seller.value) == "23503"
                assert (
                    _constraint_name(missing_seller.value)
                    == "fk_products_seller_id_sellers"
                )
                session.rollback()
                recovered = session.get(Product, product_id)
                assert recovered is not None
                session.add(
                    Product(
                        seller_id=seller_id,
                        name="Recovered Mug",
                        price=Decimal("4.50"),
                    )
                )
                session.commit()
        finally:
            engine.dispose()

        rejected_cases = (
            (
                f"""
                INSERT INTO marketplace.products (seller_id, name, price)
                VALUES ('{seller_id}', 'Zero Price', 0)
                """,
                "23514",
                "ck_products_price_positive",
            ),
            (
                f"""
                INSERT INTO marketplace.products (seller_id, name, price)
                VALUES ('{seller_id}', 'Negative Price', -1.00)
                """,
                "23514",
                "ck_products_price_positive",
            ),
            (
                f"""
                INSERT INTO marketplace.products (seller_id, name, price)
                VALUES ('{seller_id}', 'NaN Price', 'NaN'::numeric)
                """,
                "23514",
                "ck_products_price_positive",
            ),
            (
                f"""
                INSERT INTO marketplace.products (seller_id, name, price)
                VALUES ('{uuid.uuid4()}', 'Missing Seller', 1.00)
                """,
                "23503",
                "fk_products_seller_id_sellers",
            ),
            (
                f"""
                INSERT INTO marketplace.products (seller_id, name, price)
                VALUES ('{seller_id}', E' \\t ', 1.00)
                """,
                "23514",
                "ck_products_name_not_blank",
            ),
        )
        for statement, sqlstate, constraint in rejected_cases:
            with pytest.raises(psycopg.Error) as failure:
                _admin_execute(port, admin_password, statement)
            assert _sqlstate(failure.value) == sqlstate
            assert _constraint_name(failure.value) == constraint

        with pytest.raises(psycopg.Error) as restricted:
            _admin_execute(
                port,
                admin_password,
                "DELETE FROM marketplace.sellers WHERE id = %s",
                (seller_id,),
            )
        assert _sqlstate(restricted.value) == "23001"
        assert _constraint_name(restricted.value) == "fk_products_seller_id_sellers"
        assert "permission denied" not in str(restricted.value).lower()
        remaining = _admin_fetch(
            port,
            admin_password,
            "SELECT count(*) FROM marketplace.sellers WHERE id = %s",
            (seller_id,),
        )
        assert remaining == 1


def test_product_http_creation_retrieval_and_rejected_requests(api_image: str) -> None:
    del api_image
    admin_password = "admin-product-http"
    app_password = "app-product-http"
    migration_password = "product-http-migration"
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
            seller = client.post(
                "/api/v1/sellers",
                json={
                    "business_name": "Northwind Traders",
                    "email": "sales@northwind.example",
                },
            )
            assert seller.status_code == 201
            seller_id = seller.json()["id"]

            created = client.post(
                "/api/v1/products",
                json={
                    "seller_id": seller_id,
                    "name": "  Taza de café  ",
                    "price": "19.9",
                },
            )
            assert created.status_code == 201
            body = created.json()
            product_id = uuid.UUID(body["id"])
            created_at = datetime.fromisoformat(body["created_at"])
            assert created_at.tzinfo is not None
            assert body["seller_id"] == seller_id
            assert body["name"] == "Taza de café"
            assert body["price"] == "19.90"

            fetched = client.get(f"/api/v1/products/{product_id}")
            assert fetched.status_code == 200
            assert fetched.json() == body

            missing_seller = client.post(
                "/api/v1/products",
                json={
                    "seller_id": str(uuid.uuid4()),
                    "name": "Orphan Mug",
                    "price": "5.00",
                },
            )
            assert missing_seller.status_code == 404
            assert missing_seller.json() == {"detail": SELLER_NOT_FOUND_DETAIL}

            excessive = client.post(
                "/api/v1/products",
                json={
                    "seller_id": seller_id,
                    "name": "Too Precise",
                    "price": "19.990",
                },
            )
            assert excessive.status_code == 422

            subsequent = client.post(
                "/api/v1/products",
                json={
                    "seller_id": seller_id,
                    "name": "Taza de café",
                    "price": "0.01",
                },
            )
            assert subsequent.status_code == 201
            assert subsequent.json()["price"] == "0.01"
            assert subsequent.json()["name"] == "Taza de café"

            missing = client.get(f"/api/v1/products/{uuid.uuid4()}")
            assert missing.status_code == 404
            assert missing.json() == {"detail": PRODUCT_NOT_FOUND_DETAIL}

        engine = create_database_engine(_app_settings(port, app_password))
        factory = create_session_factory(engine)
        try:
            with factory() as session:
                stored = session.get(Product, product_id)
                assert stored is not None
                assert stored.price == Decimal("19.90")
                names = list(session.scalars(select(Product.name)))
                assert names.count("Taza de café") == 2
                assert "Too Precise" not in names
                assert "Orphan Mug" not in names
                current_user = session.execute(text("SELECT current_user")).scalar_one()
                assert current_user == "marketplace_app"
        finally:
            engine.dispose()


def test_product_migration_preserves_existing_customers_and_sellers(
    api_image: str,
) -> None:
    del api_image
    admin_password = "admin-product-preservation"
    app_password = "app-product-preservation"
    migration_password = "product-preservation-migration"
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
    seller_id = uuid.uuid4()
    product_id = uuid.uuid4()
    with tempfile.TemporaryDirectory() as raw_directory:
        work = Path(raw_directory)
        env = _alembic_env("127.0.0.1", port, migration_password)
        config = REPO / "pyproject.toml"
        sellers_upgrade = _alembic(
            ["upgrade", SELLERS],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert sellers_upgrade.returncode == 0, sellers_upgrade.stderr
        _admin_execute(
            port,
            admin_password,
            """
            INSERT INTO marketplace.customers (id, first_name, last_name, email)
            VALUES (%s, 'Ada', 'Lovelace', 'ada.lovelace@example.com')
            """,
            (customer_id,),
        )
        _admin_execute(
            port,
            admin_password,
            """
            INSERT INTO marketplace.sellers (id, business_name, email)
            VALUES (%s, 'Northwind Traders', 'sales@northwind.example')
            """,
            (seller_id,),
        )
        products_upgrade = _alembic(
            ["upgrade", HEAD],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert products_upgrade.returncode == 0, products_upgrade.stderr
        _admin_execute(
            port,
            admin_password,
            """
            INSERT INTO marketplace.products (id, seller_id, name, price)
            VALUES (%s, %s, 'Ceramic Mug', 19.90)
            """,
            (product_id, seller_id),
        )
        stored_price = _admin_fetch(
            port,
            admin_password,
            "SELECT price FROM marketplace.products WHERE id = %s",
            (product_id,),
        )
        assert stored_price == Decimal("19.90")
        downgraded = _alembic(
            ["downgrade", SELLERS],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert downgraded.returncode == 0, downgraded.stderr
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.products') IS NULL;",
            hidden,
        ) == "t"
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.sellers') IS NOT NULL;",
            hidden,
        ) == "t"
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.customers') IS NOT NULL;",
            hidden,
        ) == "t"
        preserved_customer = _local_sql(
            container,
            f"""
            SELECT id::text || ' ' || first_name || ' ' || last_name || ' ' || email
            FROM marketplace.customers
            WHERE id = '{customer_id}';
            """,
            hidden,
        )
        assert preserved_customer == (
            f"{customer_id} Ada Lovelace ada.lovelace@example.com"
        )
        preserved_seller = _local_sql(
            container,
            f"""
            SELECT id::text || ' ' || business_name || ' ' || email
            FROM marketplace.sellers
            WHERE id = '{seller_id}';
            """,
            hidden,
        )
        assert preserved_seller == (
            f"{seller_id} Northwind Traders sales@northwind.example"
        )
        assert _local_sql(
            container,
            "SELECT version_num FROM marketplace.alembic_version;",
            hidden,
        ) == SELLERS
