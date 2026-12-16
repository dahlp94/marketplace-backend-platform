"""Versioned marketplace API routes.

Domain routers are added to ``api_router``. ``create_app`` mounts that
router at ``/api/v1``, so endpoint paths do not repeat the version prefix.
"""

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

api_router = APIRouter()


class ApiInfoResponse(BaseModel):
    """Public description of this version of the marketplace API."""

    service: str = Field(
        title="Service",
        description="Distribution name of this service.",
        examples=["marketplace-backend-platform"],
    )
    api_version: str = Field(
        title="API version",
        description="URL version segment served by this router.",
        examples=["v1"],
    )


@api_router.get(
    "/info",
    tags=["Metadata"],
    summary="Get API information",
    response_description="Service name and API version.",
    response_model=ApiInfoResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_api_info",
)
def get_api_info() -> ApiInfoResponse:
    """Return the public name and URL version of the marketplace API."""
    return ApiInfoResponse(
        service="marketplace-backend-platform",
        api_version="v1",
    )
