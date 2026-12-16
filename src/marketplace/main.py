"""Marketplace application entry point."""

from importlib.metadata import version

from fastapi import FastAPI

from marketplace.api.router import api_router
from marketplace.core.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application.

    A missing argument loads a new Settings instance. A supplied instance is
    used as-is. Construction registers routes and metadata. It does not bind
    a socket, connect to a database, or start background work. Invalid
    settings raise before the application object exists.
    """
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
        openapi_tags=[
            {
                "name": "Metadata",
                "description": "Discovery information for the versioned HTTP API.",
            },
        ],
    )
    application.include_router(api_router, prefix="/api/v1")
    application.state.settings = resolved_settings
    return application


app = create_app()
