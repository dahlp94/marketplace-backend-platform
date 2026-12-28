"""Seller HTTP creation, retrieval, and error contracts."""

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
from marketplace.sellers.models import BUSINESS_NAME_MAX_LENGTH, Seller
from marketplace.sellers.router import (
    DATABASE_UNAVAILABLE_DETAIL,
    DUPLICATE_EMAIL_DETAIL,
    SELLER_NOT_FOUND_DETAIL,
)

_SECRET = "seller-route-secret"
_HOST = "db.internal.example"
_CREATE_PAYLOAD = {
    "business_name": "Northwind Traders",
    "email": "sales@northwind.example",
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
        "INSERT INTO marketplace.sellers",
        {},
        _PsycopgError(sqlstate, constraint_name),
    )


class _SellerStore:
    def __init__(self) -> None:
        self.by_id: dict[UUID, Seller] = {}
        self.emails: set[str] = set()


class _FakeSellerSession:
    """In-memory stand-in for the request-scoped SQLAlchemy session."""

    def __init__(
        self,
        store: _SellerStore,
        *,
        fail_on_flush: Exception | None = None,
        fail_on_commit: Exception | None = None,
        fail_on_get: Exception | None = None,
    ) -> None:
        self.store = store
        self.fail_on_flush = fail_on_flush
        self.fail_on_commit = fail_on_commit
        self.fail_on_get = fail_on_get
        self.pending: list[Seller] = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, seller: Seller) -> None:
        self.pending.append(seller)

    def flush(self) -> None:
        if self.fail_on_flush is not None:
            raise self.fail_on_flush
        for seller in self.pending:
            if seller.email in self.store.emails:
                raise _integrity_error("23505", "uq_sellers_email")
            seller.id = uuid4()
            seller.created_at = datetime.now(UTC)

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            raise self.fail_on_commit
        self.commits += 1
        for seller in self.pending:
            self.store.by_id[seller.id] = seller
            self.store.emails.add(seller.email)
        self.pending.clear()

    def rollback(self) -> None:
        self.rollbacks += 1
        self.pending.clear()

    def get(self, model: type[Seller], ident: UUID) -> Seller | None:
        del model
        if self.fail_on_get is not None:
            raise self.fail_on_get
        return self.store.by_id.get(ident)


def _application() -> FastAPI:
    return create_app(Settings(environment="test", _env_file=None))


@contextmanager
def _client_with_session(
    session: _FakeSellerSession,
    *,
    raise_server_exceptions: bool = True,
) -> Iterator[TestClient]:
    application = _application()

    def override() -> Iterator[_FakeSellerSession]:
        yield session

    application.dependency_overrides[get_db_session] = override
    with TestClient(
        application,
        raise_server_exceptions=raise_server_exceptions,
    ) as client:
        yield client


def _assert_seller_payload(payload: dict[str, object], **expected: str) -> None:
    assert set(payload) == {"id", "business_name", "email", "created_at"}
    UUID(str(payload["id"]))
    created_at = datetime.fromisoformat(str(payload["created_at"]))
    assert created_at.tzinfo is not None
    for field, value in expected.items():
        assert payload[field] == value


def test_create_seller_returns_created_representation_after_commit() -> None:
    session = _FakeSellerSession(_SellerStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)

    assert response.status_code == 201
    _assert_seller_payload(
        response.json(),
        business_name="Northwind Traders",
        email="sales@northwind.example",
    )
    assert session.commits == 1
    assert session.rollbacks == 0
    assert session.pending == []


def test_create_seller_normalizes_email_and_accepts_unicode_business_names() -> None:
    session = _FakeSellerSession(_SellerStore())

    with _client_with_session(session) as client:
        response = client.post(
            "/api/v1/sellers",
            json={
                "business_name": "  Café Müller  ",
                "email": "  Sales@Northwind.Example\t",
            },
        )

    assert response.status_code == 201
    _assert_seller_payload(
        response.json(),
        business_name="Café Müller",
        email="sales@northwind.example",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "sales@northwind.example"},
        {"business_name": "Northwind Traders"},
        {**_CREATE_PAYLOAD, "business_name": "   "},
        {**_CREATE_PAYLOAD, "business_name": "\t"},
        {**_CREATE_PAYLOAD, "business_name": "N" * (BUSINESS_NAME_MAX_LENGTH + 1)},
        {**_CREATE_PAYLOAD, "business_name": "North\x00wind"},
        {**_CREATE_PAYLOAD, "email": "not-an-email"},
        {**_CREATE_PAYLOAD, "email": "sales example@example.com"},
        {**_CREATE_PAYLOAD, "email": "josé@example.com"},
        {**_CREATE_PAYLOAD, "id": str(uuid4())},
        {**_CREATE_PAYLOAD, "created_at": "2026-12-21T00:00:00Z"},
    ],
)
def test_create_seller_rejects_invalid_payloads(payload: dict[str, str]) -> None:
    session = _FakeSellerSession(_SellerStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/sellers", json=payload)

    assert response.status_code == 422
    assert session.commits == 0
    assert session.pending == []


def test_duplicate_email_returns_conflict_and_rolls_back() -> None:
    store = _SellerStore()
    first = _FakeSellerSession(store)
    duplicate = _FakeSellerSession(store)

    with _client_with_session(first) as client:
        created = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)
    with _client_with_session(duplicate) as client:
        conflict = client.post(
            "/api/v1/sellers",
            json={
                **_CREATE_PAYLOAD,
                "email": "  SALES@NORTHWIND.EXAMPLE  ",
            },
        )

    assert created.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": DUPLICATE_EMAIL_DETAIL}
    assert duplicate.commits == 0
    assert duplicate.rollbacks == 1
    assert _SECRET not in conflict.text
    assert "INSERT" not in conflict.text
    assert "uq_sellers_email" not in conflict.text


@pytest.mark.parametrize(
    ("sqlstate", "constraint_name"),
    [
        ("23505", "uq_sellers_other"),
        ("23514", "ck_sellers_email_canonical"),
        ("23502", None),
    ],
)
def test_unrelated_integrity_failures_are_not_duplicate_emails(
    sqlstate: str,
    constraint_name: str | None,
) -> None:
    session = _FakeSellerSession(
        _SellerStore(),
        fail_on_flush=_integrity_error(sqlstate, constraint_name),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert DUPLICATE_EMAIL_DETAIL not in response.text
    assert session.commits == 0
    assert session.rollbacks == 1
    assert _SECRET not in response.text
    assert "INSERT INTO marketplace.sellers" not in response.text


def test_get_seller_returns_stored_representation() -> None:
    store = _SellerStore()
    writer = _FakeSellerSession(store)
    reader = _FakeSellerSession(store)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)
    seller_id = created.json()["id"]
    with _client_with_session(reader) as client:
        response = client.get(f"/api/v1/sellers/{seller_id}")

    assert created.status_code == 201
    assert response.status_code == 200
    assert response.json() == created.json()
    assert reader.commits == 0


def test_get_unknown_seller_returns_not_found() -> None:
    session = _FakeSellerSession(_SellerStore())

    with _client_with_session(session) as client:
        response = client.get(f"/api/v1/sellers/{uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": SELLER_NOT_FOUND_DETAIL}
    assert session.commits == 0


def test_get_seller_rejects_malformed_uuid() -> None:
    session = _FakeSellerSession(_SellerStore())

    with _client_with_session(session) as client:
        response = client.get("/api/v1/sellers/not-a-uuid")

    assert response.status_code == 422
    assert session.commits == 0


def test_seller_routes_return_503_when_database_is_unconfigured() -> None:
    application = _application()

    with TestClient(application) as client:
        created = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)
        fetched = client.get(f"/api/v1/sellers/{uuid4()}")
        info = client.get("/api/v1/info")

    assert created.status_code == 503
    assert fetched.status_code == 503
    assert "detail" in created.json()
    assert info.status_code == 200
    assert _SECRET not in created.text


def test_seller_routes_hide_database_connectivity_failures() -> None:
    failure = OperationalError(
        "SELECT 1",
        {},
        Exception(f"failed at {_HOST} password={_SECRET}"),
    )
    writer = _FakeSellerSession(_SellerStore(), fail_on_flush=failure)
    reader = _FakeSellerSession(_SellerStore(), fail_on_get=failure)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)
    with _client_with_session(reader) as client:
        fetched = client.get(f"/api/v1/sellers/{uuid4()}")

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


def test_create_seller_hides_commit_time_database_failures() -> None:
    store = _SellerStore()
    failure = OperationalError(
        "COMMIT",
        {},
        Exception(f"failed at {_HOST} password={_SECRET}"),
    )
    session = _FakeSellerSession(store, fail_on_commit=failure)

    with _client_with_session(session) as client:
        response = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    assert session.commits == 0
    assert session.rollbacks == 1
    assert store.by_id == {}
    assert _SECRET not in response.text
    assert _HOST not in response.text
    assert "COMMIT" not in response.text


def test_seller_routes_do_not_hide_programming_defects() -> None:
    session = _FakeSellerSession(
        _SellerStore(),
        fail_on_flush=InvalidRequestError("session used incorrectly"),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/sellers", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert DATABASE_UNAVAILABLE_DETAIL not in response.text
    assert "session used incorrectly" not in response.text


def test_openapi_documents_seller_routes() -> None:
    application = create_app(Settings(environment="development", _env_file=None))

    with TestClient(application) as client:
        document = client.get("/openapi.json").json()
        info = client.get("/api/v1/info")
        health = client.get("/health")

    assert info.status_code == 200
    assert health.status_code == 200
    create = document["paths"]["/api/v1/sellers"]["post"]
    retrieve = document["paths"]["/api/v1/sellers/{seller_id}"]["get"]
    assert create["operationId"] == "create_seller"
    assert create["tags"] == ["Sellers"]
    assert retrieve["operationId"] == "get_seller"
    assert retrieve["tags"] == ["Sellers"]
    assert (
        create["responses"]["201"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/SellerResponse"
    )
    assert (
        retrieve["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/SellerResponse"
    )
    assert create["responses"]["409"]["description"] == (
        "A seller with this email already exists."
    )
    assert retrieve["responses"]["404"]["description"] == (
        "No seller exists for the supplied identifier."
    )
    assert "503" in create["responses"]
    assert "503" in retrieve["responses"]
    schemas = document["components"]["schemas"]
    assert set(schemas["SellerCreate"]["required"]) == {"business_name", "email"}
    assert set(schemas["SellerResponse"]["required"]) == {
        "id",
        "business_name",
        "email",
        "created_at",
    }
    assert schemas["SellerResponse"]["properties"]["id"]["format"] == "uuid"
    assert schemas["SellerResponse"]["properties"]["created_at"]["format"] == (
        "date-time"
    )
    tag_names = [tag["name"] for tag in document["tags"]]
    assert tag_names == ["Metadata", "Health", "Customers", "Sellers", "Products"]
    assert "/api/v1/customers" in document["paths"]
    assert "/api/v1/info" in document["paths"]
    assert "/health" in document["paths"]
    assert "/ready" in document["paths"]
