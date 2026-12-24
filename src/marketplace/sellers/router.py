"""Seller creation and retrieval routes."""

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
from marketplace.sellers.models import Seller
from marketplace.sellers.schemas import SellerCreate, SellerResponse

router = APIRouter(prefix="/sellers", tags=["Sellers"])

SELLER_EMAIL_CONSTRAINT = "uq_sellers_email"
DUPLICATE_EMAIL_DETAIL = "A seller with this email already exists."
SELLER_NOT_FOUND_DETAIL = "Seller not found."
DATABASE_UNAVAILABLE_DETAIL = "The application database is unavailable."
_UNIQUE_VIOLATION_SQLSTATE = "23505"
_DATABASE_UNAVAILABLE_ERRORS = (
    OperationalError,
    InterfaceError,
    DisconnectionError,
    PoolTimeoutError,
)


class SellerErrorResponse(BaseModel):
    """Sanitized error payload for a seller request."""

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


def _is_duplicate_seller_email(error: IntegrityError) -> bool:
    """Return whether the failure is the seller email unique constraint."""
    sqlstate, constraint_name = _psycopg_diagnostics(error)
    return (
        sqlstate == _UNIQUE_VIOLATION_SQLSTATE
        and constraint_name == SELLER_EMAIL_CONSTRAINT
    )


def _database_unavailable() -> HTTPException:
    """Return a sanitized database-unavailable error."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=DATABASE_UNAVAILABLE_DETAIL,
    )


@router.post(
    "",
    summary="Create a seller",
    response_description="The stored seller.",
    response_model=SellerResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_seller",
    responses={
        status.HTTP_409_CONFLICT: {
            "model": SellerErrorResponse,
            "description": "A seller with this email already exists.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": SellerErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def create_seller(payload: SellerCreate, session: DbSession) -> SellerResponse:
    """Store a seller from validated input and return the persisted row."""
    seller = Seller(
        business_name=payload.business_name,
        email=payload.email,
    )
    session.add(seller)
    try:
        session.flush()
        response = SellerResponse.model_validate(seller)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if _is_duplicate_seller_email(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=DUPLICATE_EMAIL_DETAIL,
            ) from None
        raise
    except _DATABASE_UNAVAILABLE_ERRORS:
        session.rollback()
        raise _database_unavailable() from None
    return response


@router.get(
    "/{seller_id}",
    summary="Get a seller",
    response_description="The requested seller.",
    response_model=SellerResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_seller",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": SellerErrorResponse,
            "description": "No seller exists for the supplied identifier.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": SellerErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def get_seller(seller_id: UUID, session: DbSession) -> SellerResponse:
    """Return one seller by identifier."""
    try:
        seller = session.get(Seller, seller_id)
    except _DATABASE_UNAVAILABLE_ERRORS:
        raise _database_unavailable() from None
    if seller is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=SELLER_NOT_FOUND_DETAIL,
        )
    return SellerResponse.model_validate(seller)
