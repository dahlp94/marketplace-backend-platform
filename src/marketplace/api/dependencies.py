"""Request-scoped database session dependency."""

from collections.abc import Generator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from marketplace.core.database import DatabaseResources

DATABASE_NOT_READY_DETAIL = {
    "uninitialized": "Database resources are not initialized.",
    "unconfigured": "Database configuration is not enabled.",
    "shutdown": "Database resources have been shut down.",
}


def get_db_session(request: Request) -> Generator[Session, None, None]:
    """Yield a request-local session without automatically committing.

    The caller commits a successful write. Do not share the session across
    requests, threads, or tasks, and do not block the event loop with it.
    """
    resources = getattr(request.app.state, "database", None)
    if (
        isinstance(resources, DatabaseResources)
        and resources.status == "initialized"
        and resources.session_factory is not None
    ):
        with resources.session_factory() as session:
            yield session
        return

    state = resources.status if isinstance(resources, DatabaseResources) else None
    detail = DATABASE_NOT_READY_DETAIL.get(
        state or "",
        "Database resources are not initialized.",
    )
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=detail,
    )


DbSession = Annotated[Session, Depends(get_db_session, scope="function")]
