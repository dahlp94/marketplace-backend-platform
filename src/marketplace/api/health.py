"""Root liveness and readiness routes."""

from collections.abc import Generator, Iterator
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, DisconnectionError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from marketplace.api.dependencies import get_db_session

health_router = APIRouter()

# Connectivity and query failures only. Other SQLAlchemy errors are defects.
_DATABASE_PROBE_ERRORS = (DBAPIError, DisconnectionError, PoolTimeoutError)


class HealthResponse(BaseModel):
    """Liveness status of this process."""

    status: Literal["ok"] = Field(
        title="Status",
        description="Liveness status of this process.",
        examples=["ok"],
    )


class ReadinessResponse(BaseModel):
    """Readiness status after a successful database probe."""

    status: Literal["ready"] = Field(
        title="Status",
        description="Readiness status after the database probe succeeds.",
        examples=["ready"],
    )


class UnavailableResponse(BaseModel):
    """Readiness status when the database probe cannot succeed."""

    status: Literal["unavailable"] = Field(
        title="Status",
        description="Readiness status when the database probe fails.",
        examples=["unavailable"],
    )


def _unavailable() -> JSONResponse:
    """Return the fixed unavailable readiness response."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=UnavailableResponse(status="unavailable").model_dump(),
    )


def _session_for_probe(sessions: Iterator[Session]) -> Session | None:
    """Return a session, or None when the application database is unavailable."""
    try:
        return next(sessions)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_503_SERVICE_UNAVAILABLE:
            raise
        return None
    except _DATABASE_PROBE_ERRORS:
        return None


def _close_session(sessions: Generator[Session, None, None]) -> None:
    """Release the session opened for the readiness probe."""
    try:
        sessions.close()
    except _DATABASE_PROBE_ERRORS:
        # A dead connection can fail while the session is released.
        return


@health_router.get(
    "/health",
    tags=["Health"],
    summary="Get liveness",
    response_description="Process is running.",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_health",
)
def health() -> HealthResponse:
    """Return application liveness status."""
    return HealthResponse(status="ok")


@health_router.get(
    "/ready",
    tags=["Health"],
    summary="Get readiness",
    response_description="Application database accepted the probe.",
    response_model=ReadinessResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_readiness",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": UnavailableResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def ready(request: Request) -> ReadinessResponse | JSONResponse:
    """Return readiness after a database probe."""
    sessions = get_db_session(request)
    try:
        session = _session_for_probe(sessions)
        if session is None:
            return _unavailable()
        try:
            session.execute(text("SELECT 1"))
        except _DATABASE_PROBE_ERRORS:
            return _unavailable()
        return ReadinessResponse(status="ready")
    finally:
        _close_session(sessions)
