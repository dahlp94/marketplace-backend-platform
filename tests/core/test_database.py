"""Engine, URL, and session-factory construction."""

import logging

import psycopg
import pytest
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from marketplace.core.database import (
    CONNECT_TIMEOUT_SECONDS,
    DRIVER_NAME,
    MAX_OVERFLOW,
    POOL_SIZE,
    POOL_TIMEOUT_SECONDS,
    DatabaseConfigurationError,
    build_database_url,
    create_database_engine,
    create_session_factory,
)
from marketplace.core.database import create_engine as sqlalchemy_create_engine
from tests.support import production_settings

_PASSWORD = " p@ss:/?#[]% word "


def test_url_uses_the_psycopg_dialect_and_hides_the_password() -> None:
    settings = production_settings(db_password=_PASSWORD, db_port=5433)

    url = build_database_url(settings)

    assert isinstance(url, URL)
    assert url.drivername == DRIVER_NAME
    assert url.username == "marketplace_app"
    assert url.password == _PASSWORD
    assert url.host == "db.example"
    assert url.port == 5433
    assert url.database == "marketplace"
    rendered = str(url)
    assert rendered == url.render_as_string(hide_password=True)
    assert _PASSWORD not in rendered
    assert "***" in rendered
    assert "postgresql+psycopg://" in rendered


def test_omitted_port_is_applied_in_the_url() -> None:
    url = build_database_url(production_settings())

    assert url.port == 5432
    assert _PASSWORD not in str(url)


def test_incomplete_configuration_cannot_build_a_url() -> None:
    from marketplace.core.config import Settings

    settings = Settings.model_construct(
        environment="development",
        debug=False,
        db_host="db.example",
        db_port=None,
        db_name="marketplace",
        db_user="marketplace_app",
        db_password=None,
    )

    with pytest.raises(DatabaseConfigurationError, match="incomplete"):
        build_database_url(settings)


def test_engine_uses_the_synchronous_pool_and_does_not_connect(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    captured: dict[str, object] = {}

    def spy(url: URL, **kwargs: object) -> Engine:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return sqlalchemy_create_engine(url, **kwargs)

    def fail_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("engine construction opened a connection")

    monkeypatch.setattr("marketplace.core.database.create_engine", spy)
    monkeypatch.setattr(psycopg, "connect", fail_connect)
    settings = production_settings(db_password=_PASSWORD)

    with caplog.at_level(logging.DEBUG):
        engine = create_database_engine(settings)

    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["pool_size"] == POOL_SIZE
    assert kwargs["max_overflow"] == MAX_OVERFLOW
    assert kwargs["pool_timeout"] == POOL_TIMEOUT_SECONDS
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {"connect_timeout": CONNECT_TIMEOUT_SECONDS}
    assert kwargs["echo"] is False
    assert kwargs["hide_parameters"] is True
    assert "pool_recycle" not in kwargs
    assert "isolation_level" not in kwargs
    assert isinstance(engine.pool, QueuePool)
    assert engine.pool.size() == POOL_SIZE
    assert engine.pool._max_overflow == MAX_OVERFLOW
    assert engine.pool._timeout == POOL_TIMEOUT_SECONDS
    assert engine.pool._pre_ping is True
    assert engine.pool._recycle == -1
    assert engine.echo is False
    assert engine.hide_parameters is True
    assert _PASSWORD not in str(engine)
    assert _PASSWORD not in caplog.text
    engine.dispose()


def test_session_factory_creates_independent_sessions() -> None:
    engine = create_database_engine(production_settings())
    factory = create_session_factory(engine)

    first = factory()
    second = factory()

    assert isinstance(first, Session)
    assert isinstance(second, Session)
    assert first is not second
    assert first.bind is engine
    assert second.bind is engine
    assert first.autoflush is True
    assert first.expire_on_commit is True
    assert first.autobegin is True
    first.close()
    second.close()
    engine.dispose()


def test_engines_are_not_stored_as_module_globals() -> None:
    import marketplace.core.database as database

    first = database.create_database_engine(production_settings())
    second = database.create_database_engine(production_settings())

    assert first is not second
    for value in vars(database).values():
        assert not isinstance(value, Engine)
        assert not isinstance(value, Session)
    first.dispose()
    second.dispose()


def test_dispose_drops_checked_in_connections() -> None:
    engine = create_database_engine(production_settings())
    factory = create_session_factory(engine)
    session = factory()
    session.close()

    engine.dispose()

    assert engine.pool.status().startswith("Pool size:")
