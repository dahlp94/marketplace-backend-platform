"""Product HTTP creation, retrieval, and error contracts."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, InvalidRequestError, OperationalError

from marketplace.api.dependencies import get_db_session
from marketplace.core.config import Settings
from marketplace.main import create_app
from marketplace.products.models import PRODUCT_NAME_MAX_LENGTH, Product
from marketplace.products.router import (
    DATABASE_UNAVAILABLE_DETAIL,
    PRODUCT_NOT_FOUND_DETAIL,
    SELLER_NOT_FOUND_DETAIL,
)

_SECRET = "product-route-secret"
_HOST = "db.internal.example"
_SELLER_ID = uuid4()
_CREATE_PAYLOAD = {
    "seller_id": str(_SELLER_ID),
    "name": "Ceramic Mug",
    "price": "19.9",
}


class _Diag:
    def __init__(self, constraint_name: str | None) -> None:
        self.constraint_name = constraint_name


class _PsycopgError(Exception):
    def __init__(self, sqlstate: str, constraint_name: str | None) -> None:
        super().__init__(f"failed at {_HOST} password={_SECRET}")
        self.sqlstate = sqlstate
        self.diag = _Diag(constraint_name)


def _integrity_error(sqlstate: str, constraint_name: str | None) -> IntegrityError:
    return IntegrityError(
        "INSERT INTO marketplace.products",
        {},
        _PsycopgError(sqlstate, constraint_name),
    )


class _ProductStore:
    def __init__(self, seller_ids: set[UUID] | None = None) -> None:
        self.by_id: dict[UUID, Product] = {}
        self.seller_ids = {_SELLER_ID} if seller_ids is None else seller_ids


class _FakeProductSession:
    """In-memory stand-in for the request-scoped SQLAlchemy session."""

    def __init__(
        self,
        store: _ProductStore,
        *,
        fail_on_flush: Exception | None = None,
        fail_on_commit: Exception | None = None,
        fail_on_get: Exception | None = None,
    ) -> None:
        self.store = store
        self.fail_on_flush = fail_on_flush
        self.fail_on_commit = fail_on_commit
        self.fail_on_get = fail_on_get
        self.pending: list[Product] = []
        self.commits = 0
        self.rollbacks = 0
        self.seller_lookups = 0

    def add(self, product: Product) -> None:
        self.pending.append(product)

    def flush(self) -> None:
        if self.fail_on_flush is not None:
            raise self.fail_on_flush
        for product in self.pending:
            if product.seller_id not in self.store.seller_ids:
                raise _integrity_error("23503", "fk_products_seller_id_sellers")
            product.id = uuid4()
            product.created_at = datetime.now(UTC)

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            raise self.fail_on_commit
        self.commits += 1
        for product in self.pending:
            self.store.by_id[product.id] = product
        self.pending.clear()

    def rollback(self) -> None:
        self.rollbacks += 1
        self.pending.clear()

    def get(self, model: type[Product], ident: UUID) -> Product | None:
        del model
        if self.fail_on_get is not None:
            raise self.fail_on_get
        return self.store.by_id.get(ident)


def _application() -> FastAPI:
    return create_app(Settings(environment="test", _env_file=None))


@contextmanager
def _client_with_session(
    session: _FakeProductSession,
    *,
    raise_server_exceptions: bool = True,
) -> Iterator[TestClient]:
    application = _application()

    def override() -> Iterator[_FakeProductSession]:
        yield session

    application.dependency_overrides[get_db_session] = override
    with TestClient(
        application,
        raise_server_exceptions=raise_server_exceptions,
    ) as client:
        yield client


def _assert_product_payload(
    payload: dict[str, object],
    **expected: str,
) -> None:
    assert set(payload) == {"id", "seller_id", "name", "price", "created_at"}
    UUID(str(payload["id"]))
    UUID(str(payload["seller_id"]))
    created_at = datetime.fromisoformat(str(payload["created_at"]))
    assert created_at.tzinfo is not None
    assert isinstance(payload["price"], str)
    for field, value in expected.items():
        assert payload[field] == value


def test_create_product_returns_created_representation_after_commit() -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/products", json=_CREATE_PAYLOAD)

    assert response.status_code == 201
    _assert_product_payload(
        response.json(),
        seller_id=str(_SELLER_ID),
        name="Ceramic Mug",
        price="19.90",
    )
    assert session.commits == 1
    assert session.rollbacks == 0
    assert session.pending == []
    assert session.seller_lookups == 0


@pytest.mark.parametrize(
    ("raw", "serialized"),
    [
        ("19", "19.00"),
        ("19.9", "19.90"),
        ("19.99", "19.99"),
        ("0.01", "0.01"),
        ("9999999999.99", "9999999999.99"),
    ],
)
def test_create_product_serializes_valid_prices_with_two_decimals(
    raw: str,
    serialized: str,
) -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.post(
            "/api/v1/products",
            json={**_CREATE_PAYLOAD, "price": raw},
        )

    assert response.status_code == 201
    assert response.json()["price"] == serialized


def test_create_product_accepts_unicode_names_and_trims_whitespace() -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.post(
            "/api/v1/products",
            json={**_CREATE_PAYLOAD, "name": "  Taza de café  "},
        )

    assert response.status_code == 201
    _assert_product_payload(response.json(), name="Taza de café", price="19.90")


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Ceramic Mug", "price": "19.99"},
        {"seller_id": str(_SELLER_ID), "price": "19.99"},
        {"seller_id": str(_SELLER_ID), "name": "Ceramic Mug"},
        {**_CREATE_PAYLOAD, "seller_id": "not-a-uuid"},
        {**_CREATE_PAYLOAD, "name": "   "},
        {**_CREATE_PAYLOAD, "name": "\t"},
        {**_CREATE_PAYLOAD, "name": "N" * (PRODUCT_NAME_MAX_LENGTH + 1)},
        {**_CREATE_PAYLOAD, "name": "Cer\x00amic"},
        {**_CREATE_PAYLOAD, "price": 19.99},
        {**_CREATE_PAYLOAD, "price": 19},
        {**_CREATE_PAYLOAD, "price": True},
        {**_CREATE_PAYLOAD, "price": None},
        {**_CREATE_PAYLOAD, "price": "0"},
        {**_CREATE_PAYLOAD, "price": "19.990"},
        {**_CREATE_PAYLOAD, "price": "1e2"},
        {**_CREATE_PAYLOAD, "price": "NaN"},
        {**_CREATE_PAYLOAD, "id": str(uuid4())},
        {**_CREATE_PAYLOAD, "created_at": "2026-12-24T00:00:00Z"},
        {**_CREATE_PAYLOAD, "inventory": 3},
        {**_CREATE_PAYLOAD, "currency": "USD"},
    ],
)
def test_create_product_rejects_invalid_payloads(payload: dict[str, object]) -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/products", json=payload)

    assert response.status_code == 422
    assert session.commits == 0
    assert session.pending == []


def test_missing_seller_returns_not_found_and_rolls_back() -> None:
    session = _FakeProductSession(_ProductStore(seller_ids=set()))

    with _client_with_session(session) as client:
        response = client.post("/api/v1/products", json=_CREATE_PAYLOAD)

    assert response.status_code == 404
    assert response.json() == {"detail": SELLER_NOT_FOUND_DETAIL}
    assert session.commits == 0
    assert session.rollbacks == 1
    assert _SECRET not in response.text
    assert "INSERT" not in response.text
    assert "fk_products_seller_id_sellers" not in response.text


@pytest.mark.parametrize(
    ("sqlstate", "constraint_name"),
    [
        ("23503", "fk_products_other"),
        ("23503", None),
        ("23514", "fk_products_seller_id_sellers"),
        ("23514", "ck_products_price_positive"),
        ("23505", "uq_products_name"),
        ("23502", None),
    ],
)
def test_unrelated_integrity_failures_are_not_missing_sellers(
    sqlstate: str,
    constraint_name: str | None,
) -> None:
    session = _FakeProductSession(
        _ProductStore(),
        fail_on_flush=_integrity_error(sqlstate, constraint_name),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/products", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert SELLER_NOT_FOUND_DETAIL not in response.text
    assert session.commits == 0
    assert session.rollbacks == 1
    assert _SECRET not in response.text
    assert "INSERT INTO marketplace.products" not in response.text


def test_get_product_returns_stored_representation() -> None:
    store = _ProductStore()
    writer = _FakeProductSession(store)
    reader = _FakeProductSession(store)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/products", json=_CREATE_PAYLOAD)
    product_id = created.json()["id"]
    with _client_with_session(reader) as client:
        response = client.get(f"/api/v1/products/{product_id}")

    assert created.status_code == 201
    assert response.status_code == 200
    assert response.json() == created.json()
    assert reader.commits == 0


def test_get_unknown_product_returns_not_found() -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.get(f"/api/v1/products/{uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": PRODUCT_NOT_FOUND_DETAIL}
    assert session.commits == 0


def test_get_product_rejects_malformed_uuid() -> None:
    session = _FakeProductSession(_ProductStore())

    with _client_with_session(session) as client:
        response = client.get("/api/v1/products/not-a-uuid")

    assert response.status_code == 422
    assert session.commits == 0


def test_product_routes_return_503_when_database_is_unconfigured() -> None:
    application = _application()

    with TestClient(application) as client:
        created = client.post("/api/v1/products", json=_CREATE_PAYLOAD)
        fetched = client.get(f"/api/v1/products/{uuid4()}")
        info = client.get("/api/v1/info")

    assert created.status_code == 503
    assert fetched.status_code == 503
    assert "detail" in created.json()
    assert info.status_code == 200
    assert _SECRET not in created.text


def test_product_routes_hide_database_connectivity_failures() -> None:
    failure = OperationalError(
        "SELECT 1",
        {},
        Exception(f"failed at {_HOST} password={_SECRET}"),
    )
    writer = _FakeProductSession(_ProductStore(), fail_on_flush=failure)
    reader = _FakeProductSession(_ProductStore(), fail_on_get=failure)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/products", json=_CREATE_PAYLOAD)
    with _client_with_session(reader) as client:
        fetched = client.get(f"/api/v1/products/{uuid4()}")

    assert created.status_code == 503
    assert created.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    assert writer.rollbacks == 1
    assert writer.commits == 0
    assert fetched.status_code == 503
    assert fetched.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    assert reader.commits == 0
    for response in (created, fetched):
        assert _SECRET not in response.text
        assert _HOST not in response.text
        assert "SELECT 1" not in response.text


def test_create_product_hides_commit_time_database_failures() -> None:
    store = _ProductStore()
    failure = OperationalError(
        "COMMIT",
        {},
        Exception(f"failed at {_HOST} password={_SECRET}"),
    )
    session = _FakeProductSession(store, fail_on_commit=failure)

    with _client_with_session(session) as client:
        response = client.post("/api/v1/products", json=_CREATE_PAYLOAD)

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    assert session.commits == 0
    assert session.rollbacks == 1
    assert store.by_id == {}
    assert _SECRET not in response.text
    assert _HOST not in response.text
    assert "COMMIT" not in response.text


def test_product_routes_do_not_hide_programming_defects() -> None:
    session = _FakeProductSession(
        _ProductStore(),
        fail_on_flush=InvalidRequestError("session used incorrectly"),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/products", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert DATABASE_UNAVAILABLE_DETAIL not in response.text
    assert "session used incorrectly" not in response.text


def test_openapi_documents_product_routes_and_string_prices() -> None:
    application = create_app(Settings(environment="development", _env_file=None))

    with TestClient(application) as client:
        document = client.get("/openapi.json").json()
        info = client.get("/api/v1/info")
        health = client.get("/health")

    assert info.status_code == 200
    assert health.status_code == 200
    create = document["paths"]["/api/v1/products"]["post"]
    retrieve = document["paths"]["/api/v1/products/{product_id}"]["get"]
    assert create["operationId"] == "create_product"
    assert create["tags"] == ["Products"]
    assert retrieve["operationId"] == "get_product"
    assert retrieve["tags"] == ["Products"]
    assert (
        create["responses"]["201"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ProductResponse"
    )
    assert (
        retrieve["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ProductResponse"
    )
    assert create["responses"]["404"]["description"] == (
        "No seller exists for the supplied identifier."
    )
    assert retrieve["responses"]["404"]["description"] == (
        "No product exists for the supplied identifier."
    )
    assert "503" in create["responses"]
    assert "503" in retrieve["responses"]
    schemas = document["components"]["schemas"]
    assert set(schemas["ProductCreate"]["required"]) == {"seller_id", "name", "price"}
    assert set(schemas["ProductResponse"]["required"]) == {
        "id",
        "seller_id",
        "name",
        "price",
        "created_at",
    }
    create_price = schemas["ProductCreate"]["properties"]["price"]
    response_price = schemas["ProductResponse"]["properties"]["price"]
    assert create_price["type"] == "string"
    assert "pattern" in create_price
    assert "19.99" in create_price.get("examples", [])
    assert "USD" in create_price["description"]
    assert response_price["type"] == "string"
    assert schemas["ProductCreate"]["properties"]["seller_id"]["format"] == "uuid"
    assert schemas["ProductResponse"]["properties"]["id"]["format"] == "uuid"
    assert schemas["ProductResponse"]["properties"]["created_at"]["format"] == (
        "date-time"
    )
    tag_names = [tag["name"] for tag in document["tags"]]
    assert tag_names == ["Metadata", "Health", "Customers", "Sellers", "Products"]
    assert "/api/v1/customers" in document["paths"]
    assert "/api/v1/sellers" in document["paths"]
    assert "/api/v1/info" in document["paths"]
    assert "/health" in document["paths"]
    assert "/ready" in document["paths"]
