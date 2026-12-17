"""Application-owned PostgreSQL engines and sessions."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker

from marketplace.core.config import Settings

DRIVER_NAME = "postgresql+psycopg"
POOL_SIZE = 5
MAX_OVERFLOW = 5
POOL_TIMEOUT_SECONDS = 10
CONNECT_TIMEOUT_SECONDS = 5

DatabaseStatus = Literal["uninitialized", "unconfigured", "initialized", "shutdown"]


class DatabaseConfigurationError(RuntimeError):
    """Database resources were requested without complete configuration."""


@dataclass(frozen=True, slots=True)
class DatabaseResources:
    """Database resources owned by one application lifespan."""

    status: DatabaseStatus
    engine: Engine | None = None
    session_factory: sessionmaker[Session] | None = None

    def __post_init__(self) -> None:
        ready = self.engine is not None and self.session_factory is not None
        if self.status == "initialized" and not ready:
            raise ValueError(
                "initialized database resources require an engine and a session factory"
            )
        if self.status != "initialized" and (
            self.engine is not None or self.session_factory is not None
        ):
            raise ValueError(
                "database resources only retain an engine while initialized"
            )


def build_database_url(settings: Settings) -> URL:
    """Build a SQLAlchemy URL without rendering the password into a string."""
    password = settings.db_password
    user = settings.db_user
    host = settings.db_host
    database = settings.db_name
    port = settings.effective_db_port
    if (
        not settings.database_configured
        or password is None
        or user is None
        or host is None
        or database is None
        or port is None
    ):
        raise DatabaseConfigurationError("Database configuration is incomplete.")
    return URL.create(
        drivername=DRIVER_NAME,
        username=user,
        password=password.get_secret_value(),
        host=host,
        port=port,
        database=database,
    )


def create_database_engine(settings: Settings) -> Engine:
    """Create a pooled engine with lazy connectivity."""
    return create_engine(
        build_database_url(settings),
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
        echo=False,
        hide_parameters=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return independent sessions. Do not share one Session across requests, threads, or tasks."""
    return sessionmaker(bind=engine)
