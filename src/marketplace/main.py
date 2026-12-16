"""Marketplace application entry point."""

from fastapi import FastAPI

from marketplace.api.router import api_router


def create_app() -> FastAPI:
    """Build the ASGI application.

    Construction registers routes and metadata. It does not bind a socket,
    connect to a database, or start background work.
    """
    application = FastAPI(
        title="Marketplace Backend Platform",
        description="Transactional backend for a multi-seller marketplace.",
        version="0.1.0",
        openapi_tags=[
            {
                "name": "Metadata",
                "description": "Discovery information for the versioned HTTP API.",
            },
        ],
    )
    application.include_router(api_router, prefix="/api/v1")
    return application


app = create_app()
