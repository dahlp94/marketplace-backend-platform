"""Versioned HTTP routes mounted at /api/v1."""

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from marketplace.customers.router import router as customers_router
from marketplace.products.router import router as products_router
from marketplace.sellers.router import router as sellers_router

api_router = APIRouter()
api_router.include_router(customers_router)
api_router.include_router(sellers_router)
api_router.include_router(products_router)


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
