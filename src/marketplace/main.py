"""Marketplace application entry point."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI
from sqlalchemy.engine import Engine

from marketplace.api.health import health_router
from marketplace.api.router import api_router
from marketplace.core.config import Settings
from marketplace.core.database import (
    DatabaseResources,
    create_database_engine,
    create_session_factory,
)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Manage database resources for one application lifespan.

    Startup does not open a connection. Shutdown disposes the engine.
    """
    settings: Settings = application.state.settings
    engine: Engine | None = None
    try:
        if settings.database_configured:
            engine = await asyncio.to_thread(create_database_engine, settings)
            try:
                session_factory = create_session_factory(engine)
            except Exception:
                await asyncio.to_thread(engine.dispose)
                engine = None
                raise
            application.state.database = DatabaseResources(
                status="initialized",
                engine=engine,
                session_factory=session_factory,
            )
        else:
            application.state.database = DatabaseResources(status="unconfigured")
        yield
    finally:
        try:
            if engine is not None:
                await asyncio.to_thread(engine.dispose)
        finally:
            application.state.database = DatabaseResources(status="shutdown")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create an independently configured FastAPI application."""
    resolved_settings = Settings() if settings is None else settings
    if resolved_settings.docs_enabled:
        docs_url = "/docs"
        redoc_url = "/redoc"
        openapi_url = "/openapi.json"
    else:
        docs_url = None
        redoc_url = None
        openapi_url = None

    application = FastAPI(
        title="Marketplace Backend Platform",
        description="Transactional backend for a multi-seller marketplace.",
        version=version("marketplace-backend-platform"),
        debug=resolved_settings.debug,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
        openapi_tags=[
            {
                "name": "Metadata",
                "description": "Discovery information for the versioned HTTP API.",
            },
            {
                "name": "Health",
                "description": "Process liveness and database readiness.",
            },
            {
                "name": "Customers",
                "description": "Create and retrieve marketplace customers.",
            },
            {
                "name": "Sellers",
                "description": "Create and retrieve marketplace sellers.",
            },
            {
                "name": "Products",
                "description": "Create and retrieve marketplace products.",
            },
        ],
    )
    application.include_router(health_router)
    application.include_router(api_router, prefix="/api/v1")
    application.state.settings = resolved_settings
    application.state.database = DatabaseResources(status="uninitialized")
    return application


app = create_app()
