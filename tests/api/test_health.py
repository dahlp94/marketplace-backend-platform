"""Liveness and readiness HTTP contracts."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DisconnectionError, InvalidRequestError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session, sessionmaker

from marketplace.core.config import Settings
from marketplace.core.database import DatabaseResources
from tests.support import production_settings

_SECRET = "readiness-probe-secret"
_CLOSE_SECRET = "readiness-close-secret"
_HOST = "db.internal.example"
_INFO = {
    "service": "marketplace-backend-platform",
    "api_version": "v1",
}


def _reject_connect(*args: object, **kwargs: object) -> None:
    raise AssertionError("a database connection was opened")


def _configured_settings() -> Settings:
    return production_settings(db_password=_SECRET, db_host=_HOST)


def _leak_message(token: str) -> str:
    return f"failed at {_HOST} password={token}"


def test_health_returns_ok() -> None:
    from marketplace.main import create_app

    application = create_app(Settings(environment="test", _env_file=None))

    with TestClient(application) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ok"}
    assert response.content == b'{"status":"ok"}'


def test_health_route_does_not_depend_on_a_session() -> None:
    from marketplace.api.health import health, health_router

    route = next(
        candidate for candidate in health_router.routes if candidate.path == "/health"
    )

    assert route.endpoint is health
    assert route.dependant.dependencies == []
    assert "session" not in route.endpoint.__annotations__


def test_health_does_not_open_a_database_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    application = create_app(_configured_settings())

    with TestClient(application) as client:
        assert application.state.database.status == "initialized"
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert _SECRET not in response.text
    assert _HOST not in response.text


@pytest.mark.parametrize(
    "database_status",
    ["unconfigured", "uninitialized", "shutdown"],
)
def test_health_stays_ok_when_the_database_is_absent(
    monkeypatch: pytest.MonkeyPatch,
    database_status: str,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    application = create_app(Settings(environment="test", _env_file=None))

    with TestClient(application) as client:
        if database_status != "unconfigured":
            application.state.database = DatabaseResources(status=database_status)
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_ready_after_select_one(monkeypatch: pytest.MonkeyPatch) -> None:
    from marketplace.main import create_app

    events: list[str] = []
    binds: list[object] = []

    class RecordingSession(Session):
        def execute(self, statement, *args, **kwargs):
            events.append(statement.text)
            binds.append(self.bind)

        def commit(self) -> None:
            events.append("commit")
            super().commit()

        def close(self) -> None:
            events.append("close")
            super().close()

    def factory(engine: object) -> sessionmaker[Session]:
        return sessionmaker(bind=engine, class_=RecordingSession)

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    monkeypatch.setattr("marketplace.main.create_session_factory", factory)
    application = create_app(_configured_settings())

    with TestClient(application) as client:
        response = client.get("/ready")
        engine = application.state.database.engine

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ready"}
    assert response.content == b'{"status":"ready"}'
    assert events == ["SELECT 1", "close"]
    assert binds == [engine]
    assert _SECRET not in response.text
    assert _HOST not in response.text


@pytest.mark.parametrize(
    "database_status",
    ["unconfigured", "uninitialized", "shutdown"],
)
def test_ready_is_unavailable_without_a_database(
    monkeypatch: pytest.MonkeyPatch,
    database_status: str,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    application = create_app(Settings(environment="test", _env_file=None))

    with TestClient(application) as client:
        if database_status != "unconfigured":
            application.state.database = DatabaseResources(status=database_status)
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "unavailable"}
    assert response.content == b'{"status":"unavailable"}'
    assert "detail" not in response.json()


def _probe_error(kind: str) -> Exception:
    message = _leak_message(_SECRET)
    if kind == "query":
        return OperationalError("SELECT 1", {}, Exception(message))
    if kind == "disconnect":
        return DisconnectionError(message)
    if kind == "pool-timeout":
        return PoolTimeoutError(message)
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["query", "disconnect", "pool-timeout"])
def test_ready_returns_unavailable_when_the_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    from marketplace.main import create_app

    events: list[str] = []

    class FailingSession(Session):
        def execute(self, statement, *args, **kwargs):
            events.append(statement.text)
            raise _probe_error(kind)

        def commit(self) -> None:
            events.append("commit")
            super().commit()

        def close(self) -> None:
            events.append("close")
            super().close()

    def factory(engine: object) -> sessionmaker[Session]:
        return sessionmaker(bind=engine, class_=FailingSession)

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    monkeypatch.setattr("marketplace.main.create_session_factory", factory)
    application = create_app(_configured_settings())

    with TestClient(application) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert response.content == b'{"status":"unavailable"}'
    assert events == ["SELECT 1", "close"]
    assert _SECRET not in response.text
    assert _HOST not in response.text
    assert "SELECT 1" not in response.text
    assert "detail" not in response.text


def test_ready_is_unavailable_when_connection_acquisition_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    events: list[str] = []
    message = _leak_message(_SECRET)

    def fail_connect(*args: object, **kwargs: object) -> None:
        raise psycopg.OperationalError(message)

    original_close = Session.close

    def spy_close(self: Session) -> None:
        events.append("close")
        original_close(self)

    monkeypatch.setattr(psycopg, "connect", fail_connect)
    monkeypatch.setattr(Session, "close", spy_close)
    application = create_app(_configured_settings())

    with TestClient(application) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert response.content == b'{"status":"unavailable"}'
    assert events == ["close"]
    assert _SECRET not in response.text
    assert _HOST not in response.text
    assert message not in response.text


def test_ready_hides_database_errors_while_closing_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    events: list[str] = []

    class ClosingSession(Session):
        def execute(self, statement, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception(_leak_message(_SECRET)))

        def close(self) -> None:
            events.append("close")
            raise OperationalError(
                "ROLLBACK",
                {},
                Exception(_leak_message(_CLOSE_SECRET)),
            )

    def factory(engine: object) -> sessionmaker[Session]:
        return sessionmaker(bind=engine, class_=ClosingSession)

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    monkeypatch.setattr("marketplace.main.create_session_factory", factory)
    application = create_app(_configured_settings())

    with TestClient(application) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert events == ["close"]
    assert _SECRET not in response.text
    assert _CLOSE_SECRET not in response.text
    assert _HOST not in response.text


def test_ready_does_not_hide_programming_defects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    events: list[str] = []

    class BrokenSession(Session):
        def execute(self, statement, *args, **kwargs):
            raise InvalidRequestError("session used incorrectly")

        def close(self) -> None:
            events.append("close")
            super().close()

    def factory(engine: object) -> sessionmaker[Session]:
        return sessionmaker(bind=engine, class_=BrokenSession)

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    monkeypatch.setattr("marketplace.main.create_session_factory", factory)
    application = create_app(_configured_settings())

    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.get("/ready")

    assert response.status_code == 500
    assert response.content != b'{"status":"unavailable"}'
    assert "session used incorrectly" not in response.text
    assert _SECRET not in response.text
    assert events == ["close"]


def test_openapi_documents_health_and_readiness() -> None:
    from marketplace.main import create_app

    application = create_app(Settings(environment="development", _env_file=None))

    with TestClient(application) as client:
        response = client.get("/openapi.json")
        info = client.get("/api/v1/info")
        assert client.get("/api/v1/health").status_code == 404
        assert client.get("/api/v1/ready").status_code == 404

    assert info.status_code == 200
    assert info.json() == _INFO
    document = response.json()
    assert "/health" in document["paths"]
    assert "/ready" in document["paths"]
    assert "/api/v1/health" not in document["paths"]
    assert "/api/v1/ready" not in document["paths"]
    assert set(document["paths"]["/health"]) == {"get"}
    assert set(document["paths"]["/ready"]) == {"get"}

    health = document["paths"]["/health"]["get"]
    assert health["operationId"] == "get_health"
    assert health["tags"] == ["Health"]
    assert "503" not in health["responses"]
    health_schema = health["responses"]["200"]["content"]["application/json"]["schema"]
    assert health_schema["$ref"] == "#/components/schemas/HealthResponse"

    ready = document["paths"]["/ready"]["get"]
    assert ready["operationId"] == "get_readiness"
    assert ready["tags"] == ["Health"]
    ready_schema = ready["responses"]["200"]["content"]["application/json"]["schema"]
    assert ready_schema["$ref"] == "#/components/schemas/ReadinessResponse"
    unavailable = ready["responses"]["503"]
    assert unavailable["description"] == "The application database is unavailable."
    unavailable_schema = unavailable["content"]["application/json"]["schema"]
    assert unavailable_schema["$ref"] == "#/components/schemas/UnavailableResponse"

    schemas = document["components"]["schemas"]
    assert schemas["HealthResponse"]["properties"]["status"]["const"] == "ok"
    assert schemas["ReadinessResponse"]["properties"]["status"]["const"] == "ready"
    assert schemas["UnavailableResponse"]["properties"]["status"]["const"] == (
        "unavailable"
    )
    assert set(schemas["HealthResponse"]["required"]) == {"status"}
    assert set(schemas["ReadinessResponse"]["required"]) == {"status"}
    assert set(schemas["UnavailableResponse"]["required"]) == {"status"}
    tag_names = [tag["name"] for tag in document["tags"]]
    assert tag_names == ["Metadata", "Health", "Customers", "Sellers", "Products"]
