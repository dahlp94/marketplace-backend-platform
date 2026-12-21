"""Customer request validation and response construction."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from marketplace.customers.models import EMAIL_MAX_LENGTH, NAME_MAX_LENGTH, Customer
from marketplace.customers.schemas import CustomerCreate, CustomerResponse


def test_customer_create_trims_names_and_normalizes_email() -> None:
    payload = CustomerCreate(
        first_name="  José  ",
        last_name="\tGarcía\n",
        email="  Jose.Garcia@Example.COM\t",
    )

    assert payload.first_name == "José"
    assert payload.last_name == "García"
    assert payload.email == "jose.garcia@example.com"


@pytest.mark.parametrize(
    "email",
    [
        "not-an-email",
        "ada@",
        "@example.com",
        "ada example@example.com",
        "ada@ex ample.com",
        "ada..lovelace@example.com",
    ],
)
def test_customer_create_rejects_invalid_email_syntax(email: str) -> None:
    with pytest.raises(ValidationError):
        CustomerCreate(first_name="Ada", last_name="Lovelace", email=email)


def test_customer_create_rejects_non_ascii_email_before_normalization() -> None:
    with pytest.raises(ValidationError):
        CustomerCreate(
            first_name="Ada",
            last_name="Lovelace",
            email="José@Example.COM",
        )


@pytest.mark.parametrize("field", ["first_name", "last_name"])
@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_customer_create_rejects_blank_names(field: str, value: str) -> None:
    payload = {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "email": "ada.lovelace@example.com",
        field: value,
    }

    with pytest.raises(ValidationError):
        CustomerCreate.model_validate(payload)


def test_customer_create_enforces_name_and_email_length_limits() -> None:
    CustomerCreate(
        first_name="A" * NAME_MAX_LENGTH,
        last_name="L" * NAME_MAX_LENGTH,
        email=f"{'a' * 64}@{'b' * 63}.{'c' * 57}.example.com",
    )

    with pytest.raises(ValidationError):
        CustomerCreate(
            first_name="A" * (NAME_MAX_LENGTH + 1),
            last_name="Lovelace",
            email="ada.lovelace@example.com",
        )
    with pytest.raises(ValidationError):
        CustomerCreate(
            first_name="Ada",
            last_name="Lovelace",
            email=f"{'a' * 64}@{'b' * (EMAIL_MAX_LENGTH - 64)}.com",
        )


def test_customer_create_rejects_database_controlled_fields() -> None:
    with pytest.raises(ValidationError):
        CustomerCreate.model_validate(
            {
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada.lovelace@example.com",
                "id": str(uuid4()),
                "created_at": datetime.now(UTC).isoformat(),
            }
        )


def test_customer_response_reads_orm_attributes() -> None:
    customer = Customer(
        first_name="Ada",
        last_name="Lovelace",
        email="ada.lovelace@example.com",
    )
    customer.id = uuid4()
    customer.created_at = datetime.now(UTC)

    response = CustomerResponse.model_validate(customer)

    assert response.id == customer.id
    assert response.first_name == "Ada"
    assert response.email == "ada.lovelace@example.com"
    assert response.created_at.tzinfo is not None
