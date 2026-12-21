"""Customer creation and retrieval routes."""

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
from marketplace.customers.models import Customer
from marketplace.customers.schemas import CustomerCreate, CustomerResponse

router = APIRouter(prefix="/customers", tags=["Customers"])

CUSTOMER_EMAIL_CONSTRAINT = "uq_customers_email"
DUPLICATE_EMAIL_DETAIL = "A customer with this email already exists."
CUSTOMER_NOT_FOUND_DETAIL = "Customer not found."
DATABASE_UNAVAILABLE_DETAIL = "The application database is unavailable."
_UNIQUE_VIOLATION_SQLSTATE = "23505"
_DATABASE_UNAVAILABLE_ERRORS = (
    OperationalError,
    InterfaceError,
    DisconnectionError,
    PoolTimeoutError,
)


class CustomerErrorResponse(BaseModel):
    """Sanitized error payload for a customer request."""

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


def _is_duplicate_customer_email(error: IntegrityError) -> bool:
    """Return whether the failure is the customer email unique constraint."""
    sqlstate, constraint_name = _psycopg_diagnostics(error)
    return (
        sqlstate == _UNIQUE_VIOLATION_SQLSTATE
        and constraint_name == CUSTOMER_EMAIL_CONSTRAINT
    )


def _database_unavailable() -> HTTPException:
    """Return a sanitized database-unavailable error."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=DATABASE_UNAVAILABLE_DETAIL,
    )


@router.post(
    "",
    summary="Create a customer",
    response_description="The stored customer.",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_customer",
    responses={
        status.HTTP_409_CONFLICT: {
            "model": CustomerErrorResponse,
            "description": "A customer with this email already exists.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": CustomerErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def create_customer(payload: CustomerCreate, session: DbSession) -> CustomerResponse:
    """Store a customer from validated input and return the persisted row."""
    customer = Customer(
        first_name=payload.first_name,
        last_name=payload.last_name,
        email=payload.email,
    )
    session.add(customer)
    try:
        session.flush()
        response = CustomerResponse.model_validate(customer)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if _is_duplicate_customer_email(exc):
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
    "/{customer_id}",
    summary="Get a customer",
    response_description="The requested customer.",
    response_model=CustomerResponse,
    status_code=status.HTTP_200_OK,
    operation_id="get_customer",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": CustomerErrorResponse,
            "description": "No customer exists for the supplied identifier.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": CustomerErrorResponse,
            "description": "The application database is unavailable.",
        },
    },
)
def get_customer(customer_id: UUID, session: DbSession) -> CustomerResponse:
    """Return one customer by identifier."""
    try:
        customer = session.get(Customer, customer_id)
    except _DATABASE_UNAVAILABLE_ERRORS:
        raise _database_unavailable() from None
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=CUSTOMER_NOT_FOUND_DETAIL,
        )
    return CustomerResponse.model_validate(customer)
