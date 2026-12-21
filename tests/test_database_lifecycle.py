"""Application lifespan ownership and the session dependency."""

from collections.abc import Iterator

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from marketplace.api.dependencies import (
    DATABASE_NOT_READY_DETAIL,
    DbSession,
    get_db_session,
)
from marketplace.core.config import Settings
from marketplace.core.database import DatabaseResources, create_database_engine
from tests.support import production_settings

_INFO = {
    "service": "marketplace-backend-platform",
    "api_version": "v1",
}
_PASSWORD = "lifecycle-secret"


def _request_for(application: FastAPI) -> Request:
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/__test__/session",
            "raw_path": b"/__test__/session",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 80),
            "app": application,
        }
    )


def _reject_connect(*args: object, **kwargs: object) -> None:
    raise AssertionError("a database connection was opened")


def test_db_session_dependency_uses_function_scope() -> None:
    dependency = DbSession.__metadata__[0]

    assert dependency.dependency is get_db_session
    assert dependency.scope == "function"


def test_info_route_does_not_depend_on_a_session() -> None:
    from marketplace.api.router import api_router

    route = next(
        candidate
        for candidate in api_router.routes
        if getattr(candidate, "path", None) == "/info"
    )

    assert route.dependant.dependencies == []
    assert "session" not in route.endpoint.__annotations__


def test_unconfigured_lifespan_and_info_do_not_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    application = create_app(Settings(environment="test", _env_file=None))
    assert application.state.database.status == "uninitialized"

    with TestClient(application) as client:
        assert application.state.database.status == "unconfigured"
        assert application.state.database.engine is None
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.json() == _INFO
    assert application.state.database.status == "shutdown"
    assert application.state.database.engine is None
    assert application.state.database.session_factory is None


def test_configured_lifespan_is_lazy_and_info_stays_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setattr(psycopg, "connect", _reject_connect)
    application = create_app(production_settings(db_password=_PASSWORD))

    with TestClient(application) as client:
        assert application.state.database.status == "initialized"
        assert isinstance(application.state.database.engine, Engine)
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.json() == _INFO
    assert _PASSWORD not in response.text
    assert application.state.database.status == "shutdown"
    assert application.state.database.engine is None


def test_applications_own_independent_engines() -> None:
    from marketplace.main import create_app

    first = create_app(production_settings())
    second = create_app(production_settings(db_name="other"))

    with TestClient(first) as first_client, TestClient(second) as second_client:
        first_engine = first.state.database.engine
        second_engine = second.state.database.engine
        assert first_engine is not second_engine
        assert first_client.get("/api/v1/info").status_code == 200
        assert second_client.get("/api/v1/info").status_code == 200

    assert first.state.database.engine is None
    assert second.state.database.engine is None


def test_startup_failure_disposes_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    from marketplace.main import create_app

    disposed: list[Engine] = []
    original_dispose = Engine.dispose

    def spy_dispose(self: Engine, close: bool = True) -> None:
        disposed.append(self)
        original_dispose(self, close=close)

    def fail_factory(engine: Engine) -> sessionmaker[Session]:
        raise RuntimeError("factory failed")

    monkeypatch.setattr(Engine, "dispose", spy_dispose)
    monkeypatch.setattr("marketplace.main.create_session_factory", fail_factory)
    application = create_app(production_settings())

    with pytest.raises(RuntimeError, match="factory failed"):
        with TestClient(application):
            pass

    assert len(disposed) == 1
    assert application.state.database == DatabaseResources(status="shutdown")


def test_repeated_lifespans_do_not_reuse_a_disposed_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    created: list[Engine] = []
    disposed: list[Engine] = []
    original_create = create_database_engine
    original_dispose = Engine.dispose

    def spy_create(settings: Settings) -> Engine:
        engine = original_create(settings)
        created.append(engine)
        return engine

    def spy_dispose(self: Engine, close: bool = True) -> None:
        disposed.append(self)
        original_dispose(self, close=close)

    monkeypatch.setattr("marketplace.main.create_database_engine", spy_create)
    monkeypatch.setattr(Engine, "dispose", spy_dispose)
    application = create_app(production_settings())

    with TestClient(application):
        assert application.state.database.engine is created[0]
    assert application.state.database.status == "shutdown"
    with TestClient(application):
        assert application.state.database.engine is created[1]

    assert created[0] is not created[1]
    assert disposed[0] is created[0]
    assert application.state.database.engine is None


def test_session_dependency_closes_without_committing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    events: list[str] = []

    class TrackingSession(Session):
        def commit(self) -> None:
            events.append("commit")
            super().commit()

        def close(self) -> None:
            events.append("close")
            super().close()

    def factory(engine: Engine) -> sessionmaker[Session]:
        return sessionmaker(bind=engine, class_=TrackingSession)

    monkeypatch.setattr("marketplace.main.create_session_factory", factory)
    application = create_app(production_settings())

    @application.get("/__test__/session")
    def read_session(session: DbSession) -> dict[str, bool]:
        return {"active": session.in_transaction()}

    @application.get("/__test__/boom")
    def explode(session: DbSession) -> dict[str, bool]:
        raise RuntimeError("boom")

    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.get("/__test__/session")
        assert response.status_code == 200
        assert events == ["close"]
        events.clear()
        failed = client.get("/__test__/boom")

    assert failed.status_code == 500
    assert "commit" not in events
    assert "close" in events


def test_missing_database_resources_return_a_safe_error() -> None:
    from marketplace.main import create_app

    application = create_app(Settings(environment="development", _env_file=None))

    @application.get("/__test__/session")
    def read_session(session: DbSession) -> dict[str, str]:
        return {"unexpected": "called"}

    with TestClient(application) as client:
        response = client.get("/__test__/session")

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_NOT_READY_DETAIL["unconfigured"]}
    assert "password" not in response.text

    generator = get_db_session(_request_for(application))
    with pytest.raises(Exception) as exc_info:
        next(generator)
    assert getattr(exc_info.value, "status_code", None) == 503
    assert exc_info.value.detail == DATABASE_NOT_READY_DETAIL["shutdown"]

    fresh = create_app(Settings(environment="development", _env_file=None))
    generator = get_db_session(_request_for(fresh))
    with pytest.raises(Exception) as uninitialized:
        next(generator)
    assert uninitialized.value.detail == DATABASE_NOT_READY_DETAIL["uninitialized"]


def test_session_dependency_can_be_substituted() -> None:
    from marketplace.main import create_app

    application = create_app(Settings(environment="development", _env_file=None))
    marker = {"substituted": True}

    def override() -> Iterator[dict[str, bool]]:
        yield marker

    application.dependency_overrides[get_db_session] = override

    @application.get("/__test__/session")
    def read_session(session: DbSession) -> dict[str, bool]:
        return {"substituted": session is marker}

    with TestClient(application) as client:
        response = client.get("/__test__/session")

    assert response.status_code == 200
    assert response.json() == {"substituted": True}
