"""Product creation and retrieval routes."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import (
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from marketplace.api.dependencies import DbSession
from marketplace.products.models import Product
from marketplace.products.schemas import ProductCreate, ProductResponse

router = APIRouter(prefix="/products", tags=["Products"])

PRODUCT_SELLER_FK = "fk_products_seller_id_sellers"
SELLER_NOT_FOUND_DETAIL = "Seller not found."
PRODUCT_NOT_FOUND_DETAIL = "Product not found."
DATABASE_UNAVAILABLE_DETAIL = "The application database is unavailable."
_FOREIGN_KEY_VIOLATION_SQLSTATE = "23503"
_DATABASE_UNAVAILABLE_ERRORS = (
    OperationalError,
    InterfaceError,
    DisconnectionError,
    PoolTimeoutError,
)


class ProductErrorResponse(BaseModel):
    """Sanitized error payload for a product request."""

    detail: str = Field(
        title="Detail",
        description="Safe error message for the client.",
    )


def _psycopg_diagnostics(error: IntegrityError) -> tuple[str | None, str | None]:
    """Return SQLSTATE and constraint name from a wrapped psycopg error."""
    orig = error.orig
    sqlstate = getattr(orig, "sqlstate", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    return (
        sqlstate if isinstance(sqlstate, str) else None,
        constraint_name if isinstance(constraint_name, str) else None,
    )


def _is_missing_seller(error: IntegrityError) -> bool:
    """Return whether the failure is the product seller foreign key."""
    sqlstate, constraint_name = _psycopg_diagnostics(error)
    return (
        sqlstate == _FOREIGN_KEY_VIOLATION_SQLSTATE
        and constraint_name == PRODUCT_SELLER_FK
    )


def _database_unavailable() -> HTTPException:
    """Return a sanitized database-unavailable error."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=DATABASE_UNAVAILABLE_DETAIL,
    )


@router.post(
    "",
    summary="Create a product",
    response_description="The stored product.",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_product",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ProductErrorResponse,
            "description": "No seller exists for the supplied identifier.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ProductErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def create_product(payload: ProductCreate, session: DbSession) -> ProductResponse:
    """Store a product from validated input and return the persisted row."""
    product = Product(
        seller_id=payload.seller_id,
        name=payload.name,
        price=payload.price,
    )
    session.add(product)
    try:
        session.flush()
        response = ProductResponse.model_validate(product)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if _is_missing_seller(exc):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=SELLER_NOT_FOUND_DETAIL,
            ) from None
        raise
    except _DATABASE_UNAVAILABLE_ERRORS:
        session.rollback()
        raise _database_unavailable() from None
    return response


@router.get(
    "/{product_id}",
    summary="Get a product",
    response_description="The requested product.",
    response_model=ProductResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_product",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ProductErrorResponse,
            "description": "No product exists for the supplied identifier.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ProductErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def get_product(product_id: UUID, session: DbSession) -> ProductResponse:
    """Return one product by identifier."""
    try:
        product = session.get(Product, product_id)
    except _DATABASE_UNAVAILABLE_ERRORS:
        raise _database_unavailable() from None
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PRODUCT_NOT_FOUND_DETAIL,
        )
    return ProductResponse.model_validate(product)
