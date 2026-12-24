"""Seller request validation and response construction."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from marketplace.common.email import EMAIL_MAX_LENGTH
from marketplace.sellers.models import BUSINESS_NAME_MAX_LENGTH, Seller
from marketplace.sellers.schemas import SellerCreate, SellerResponse


def test_seller_create_trims_business_name_and_normalizes_email() -> None:
    payload = SellerCreate(
        business_name="  Café Müller  ",
        email="  Sales@Northwind.Example\t",
    )

    assert payload.business_name == "Café Müller"
    assert payload.email == "sales@northwind.example"


@pytest.mark.parametrize(
    "email",
    [
        "not-an-email",
        "sales@",
        "@example.com",
        "sales example@example.com",
        "sales@ex ample.com",
        "sales..desk@example.com",
    ],
)
def test_seller_create_rejects_invalid_email_syntax(email: str) -> None:
    with pytest.raises(ValidationError):
        SellerCreate(business_name="Northwind Traders", email=email)


def test_seller_create_rejects_non_ascii_email_before_normalization() -> None:
    with pytest.raises(ValidationError):
        SellerCreate(
            business_name="Northwind Traders",
            email="José@Example.COM",
        )


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_seller_create_rejects_blank_business_names(value: str) -> None:
    with pytest.raises(ValidationError):
        SellerCreate(business_name=value, email="sales@northwind.example")


def test_seller_create_rejects_embedded_null_business_names() -> None:
    with pytest.raises(ValidationError):
        SellerCreate(
            business_name="North\x00wind",
            email="sales@northwind.example",
        )


def test_seller_create_enforces_business_name_and_email_length_limits() -> None:
    SellerCreate(
        business_name="N" * BUSINESS_NAME_MAX_LENGTH,
        email=f"{'a' * 64}@{'b' * 63}.{'c' * 57}.example.com",
    )

    with pytest.raises(ValidationError):
        SellerCreate(
            business_name="N" * (BUSINESS_NAME_MAX_LENGTH + 1),
            email="sales@northwind.example",
        )
    with pytest.raises(ValidationError):
        SellerCreate(
            business_name="Northwind Traders",
            email=f"{'a' * 64}@{'b' * (EMAIL_MAX_LENGTH - 64)}.com",
        )


def test_seller_create_rejects_database_controlled_fields() -> None:
    with pytest.raises(ValidationError):
        SellerCreate.model_validate(
            {
                "business_name": "Northwind Traders",
                "email": "sales@northwind.example",
                "id": str(uuid4()),
                "created_at": datetime.now(UTC).isoformat(),
            }
        )


def test_seller_response_reads_orm_attributes() -> None:
    seller = Seller(
        business_name="Northwind Traders",
        email="sales@northwind.example",
    )
    seller.id = uuid4()
    seller.created_at = datetime.now(UTC)

    response = SellerResponse.model_validate(seller)

    assert response.id == seller.id
    assert response.business_name == "Northwind Traders"
    assert response.email == "sales@northwind.example"
    assert response.created_at.tzinfo is not None
