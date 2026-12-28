"""Customer HTTP creation, retrieval, and error contracts."""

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
from marketplace.customers.models import NAME_MAX_LENGTH, Customer
from marketplace.customers.router import (
    CUSTOMER_NOT_FOUND_DETAIL,
    DATABASE_UNAVAILABLE_DETAIL,
    DUPLICATE_EMAIL_DETAIL,
)
from marketplace.main import create_app

_SECRET = "customer-route-secret"
_HOST = "db.internal.example"
_CREATE_PAYLOAD = {
    "first_name": "Ada",
    "last_name": "Lovelace",
    "email": "ada.lovelace@example.com",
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
        "INSERT INTO marketplace.customers",
        {},
        _PsycopgError(sqlstate, constraint_name),
    )


class _CustomerStore:
    def __init__(self) -> None:
        self.by_id: dict[UUID, Customer] = {}
        self.emails: set[str] = set()


class _FakeCustomerSession:
    """In-memory stand-in for the request-scoped SQLAlchemy session."""

    def __init__(
        self,
        store: _CustomerStore,
        *,
        fail_on_flush: Exception | None = None,
        fail_on_get: Exception | None = None,
    ) -> None:
        self.store = store
        self.fail_on_flush = fail_on_flush
        self.fail_on_get = fail_on_get
        self.pending: list[Customer] = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, customer: Customer) -> None:
        self.pending.append(customer)

    def flush(self) -> None:
        if self.fail_on_flush is not None:
            raise self.fail_on_flush
        for customer in self.pending:
            if customer.email in self.store.emails:
                raise _integrity_error("23505", "uq_customers_email")
            customer.id = uuid4()
            customer.created_at = datetime.now(UTC)

    def commit(self) -> None:
        self.commits += 1
        for customer in self.pending:
            self.store.by_id[customer.id] = customer
            self.store.emails.add(customer.email)
        self.pending.clear()

    def rollback(self) -> None:
        self.rollbacks += 1
        self.pending.clear()

    def get(self, model: type[Customer], ident: UUID) -> Customer | None:
        del model
        if self.fail_on_get is not None:
            raise self.fail_on_get
        return self.store.by_id.get(ident)


def _application() -> FastAPI:
    return create_app(Settings(environment="test", _env_file=None))


@contextmanager
def _client_with_session(
    session: _FakeCustomerSession,
    *,
    raise_server_exceptions: bool = True,
) -> Iterator[TestClient]:
    application = _application()

    def override() -> Iterator[_FakeCustomerSession]:
        yield session

    application.dependency_overrides[get_db_session] = override
    with TestClient(
        application,
        raise_server_exceptions=raise_server_exceptions,
    ) as client:
        yield client


def _assert_customer_payload(payload: dict[str, object], **expected: str) -> None:
    assert set(payload) == {"id", "first_name", "last_name", "email", "created_at"}
    UUID(str(payload["id"]))
    created_at = datetime.fromisoformat(str(payload["created_at"]))
    assert created_at.tzinfo is not None
    for field, value in expected.items():
        assert payload[field] == value


def test_create_customer_returns_created_representation() -> None:
    session = _FakeCustomerSession(_CustomerStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)

    assert response.status_code == 201
    _assert_customer_payload(
        response.json(),
        first_name="Ada",
        last_name="Lovelace",
        email="ada.lovelace@example.com",
    )
    assert session.commits == 1
    assert session.rollbacks == 0


def test_create_customer_normalizes_email_and_accepts_unicode_names() -> None:
    session = _FakeCustomerSession(_CustomerStore())

    with _client_with_session(session) as client:
        response = client.post(
            "/api/v1/customers",
            json={
                "first_name": "  José  ",
                "last_name": "García",
                "email": "  Jose.Garcia@Example.COM\t",
            },
        )

    assert response.status_code == 201
    _assert_customer_payload(
        response.json(),
        first_name="José",
        last_name="García",
        email="jose.garcia@example.com",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"last_name": "Lovelace", "email": "ada.lovelace@example.com"},
        {"first_name": "Ada", "email": "ada.lovelace@example.com"},
        {"first_name": "Ada", "last_name": "Lovelace"},
        {**_CREATE_PAYLOAD, "first_name": "   "},
        {**_CREATE_PAYLOAD, "last_name": "\t"},
        {**_CREATE_PAYLOAD, "first_name": "A" * (NAME_MAX_LENGTH + 1)},
        {**_CREATE_PAYLOAD, "first_name": "Jo\x00hn"},
        {**_CREATE_PAYLOAD, "last_name": "Do\x00e"},
        {**_CREATE_PAYLOAD, "email": "not-an-email"},
        {**_CREATE_PAYLOAD, "email": "ada example@example.com"},
        {**_CREATE_PAYLOAD, "email": "josé@example.com"},
        {**_CREATE_PAYLOAD, "id": str(uuid4())},
        {**_CREATE_PAYLOAD, "created_at": "2026-12-20T00:00:00Z"},
    ],
)
def test_create_customer_rejects_invalid_payloads(payload: dict[str, str]) -> None:
    session = _FakeCustomerSession(_CustomerStore())

    with _client_with_session(session) as client:
        response = client.post("/api/v1/customers", json=payload)

    assert response.status_code == 422
    assert session.commits == 0
    assert session.pending == []


def test_duplicate_email_returns_conflict_and_rolls_back() -> None:
    store = _CustomerStore()
    first = _FakeCustomerSession(store)
    duplicate = _FakeCustomerSession(store)

    with _client_with_session(first) as client:
        created = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)
    with _client_with_session(duplicate) as client:
        conflict = client.post(
            "/api/v1/customers",
            json={
                **_CREATE_PAYLOAD,
                "email": "  ADA.LOVELACE@EXAMPLE.COM  ",
            },
        )

    assert created.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": DUPLICATE_EMAIL_DETAIL}
    assert duplicate.commits == 0
    assert duplicate.rollbacks == 1
    assert _SECRET not in conflict.text
    assert "INSERT" not in conflict.text
    assert "uq_customers_email" not in conflict.text


@pytest.mark.parametrize(
    ("sqlstate", "constraint_name"),
    [
        ("23505", "uq_customers_other"),
        ("23514", "ck_customers_email_canonical"),
        ("23502", None),
    ],
)
def test_unrelated_integrity_failures_are_not_duplicate_emails(
    sqlstate: str,
    constraint_name: str | None,
) -> None:
    session = _FakeCustomerSession(
        _CustomerStore(),
        fail_on_flush=_integrity_error(sqlstate, constraint_name),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert DUPLICATE_EMAIL_DETAIL not in response.text
    assert session.commits == 0
    assert session.rollbacks == 1
    assert _SECRET not in response.text
    assert "INSERT INTO marketplace.customers" not in response.text


def test_get_customer_returns_stored_representation() -> None:
    store = _CustomerStore()
    writer = _FakeCustomerSession(store)
    reader = _FakeCustomerSession(store)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)
    customer_id = created.json()["id"]
    with _client_with_session(reader) as client:
        response = client.get(f"/api/v1/customers/{customer_id}")

    assert created.status_code == 201
    assert response.status_code == 200
    assert response.json() == created.json()
    assert reader.commits == 0


def test_get_unknown_customer_returns_not_found() -> None:
    session = _FakeCustomerSession(_CustomerStore())

    with _client_with_session(session) as client:
        response = client.get(f"/api/v1/customers/{uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": CUSTOMER_NOT_FOUND_DETAIL}
    assert session.commits == 0


def test_get_customer_rejects_malformed_uuid() -> None:
    session = _FakeCustomerSession(_CustomerStore())

    with _client_with_session(session) as client:
        response = client.get("/api/v1/customers/not-a-uuid")

    assert response.status_code == 422
    assert session.commits == 0


def test_customer_routes_return_503_when_database_is_unconfigured() -> None:
    application = _application()

    with TestClient(application) as client:
        created = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)
        fetched = client.get(f"/api/v1/customers/{uuid4()}")
        info = client.get("/api/v1/info")

    assert created.status_code == 503
    assert fetched.status_code == 503
    assert "detail" in created.json()
    assert info.status_code == 200
    assert _SECRET not in created.text


def test_customer_routes_hide_database_connectivity_failures() -> None:
    failure = OperationalError(
        "SELECT 1",
        {},
        Exception(f"failed at {_HOST} password={_SECRET}"),
    )
    writer = _FakeCustomerSession(_CustomerStore(), fail_on_flush=failure)
    reader = _FakeCustomerSession(_CustomerStore(), fail_on_get=failure)

    with _client_with_session(writer) as client:
        created = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)
    with _client_with_session(reader) as client:
        fetched = client.get(f"/api/v1/customers/{uuid4()}")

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


def test_customer_routes_do_not_hide_programming_defects() -> None:
    session = _FakeCustomerSession(
        _CustomerStore(),
        fail_on_flush=InvalidRequestError("session used incorrectly"),
    )

    with _client_with_session(session, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/customers", json=_CREATE_PAYLOAD)

    assert response.status_code == 500
    assert DATABASE_UNAVAILABLE_DETAIL not in response.text
    assert "session used incorrectly" not in response.text


def test_openapi_documents_customer_routes() -> None:
    application = create_app(Settings(environment="development", _env_file=None))

    with TestClient(application) as client:
        document = client.get("/openapi.json").json()
        info = client.get("/api/v1/info")
        health = client.get("/health")

    assert info.status_code == 200
    assert health.status_code == 200
    create = document["paths"]["/api/v1/customers"]["post"]
    retrieve = document["paths"]["/api/v1/customers/{customer_id}"]["get"]
    assert create["operationId"] == "create_customer"
    assert create["tags"] == ["Customers"]
    assert retrieve["operationId"] == "get_customer"
    assert retrieve["tags"] == ["Customers"]
    assert (
        create["responses"]["201"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/CustomerResponse"
    )
    assert (
        retrieve["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/CustomerResponse"
    )
    assert create["responses"]["409"]["description"] == (
        "A customer with this email already exists."
    )
    assert retrieve["responses"]["404"]["description"] == (
        "No customer exists for the supplied identifier."
    )
    assert "503" in create["responses"]
    assert "503" in retrieve["responses"]
    schemas = document["components"]["schemas"]
    assert set(schemas["CustomerCreate"]["required"]) == {
        "first_name",
        "last_name",
        "email",
    }
    assert set(schemas["CustomerResponse"]["required"]) == {
        "id",
        "first_name",
        "last_name",
        "email",
        "created_at",
    }
    assert schemas["CustomerResponse"]["properties"]["id"]["format"] == "uuid"
    assert schemas["CustomerResponse"]["properties"]["created_at"]["format"] == (
        "date-time"
    )
    tag_names = [tag["name"] for tag in document["tags"]]
    assert tag_names == ["Metadata", "Health", "Customers", "Sellers", "Products"]
    assert "/api/v1/info" in document["paths"]
    assert "/health" in document["paths"]
    assert "/ready" in document["paths"]
