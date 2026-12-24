"""Shared email normalization and HTTP validation."""

import pytest

from marketplace.common.email import (
    ASCII_WHITESPACE,
    EMAIL_MAX_LENGTH,
    canonical_http_email,
    normalize_email,
)
from marketplace.customers.schemas import CustomerCreate
from marketplace.sellers.schemas import SellerCreate


def test_normalize_email_trims_ascii_whitespace_and_lowercases() -> None:
    assert normalize_email("\t Ada.Lovelace@Example.COM\r\n") == (
        "ada.lovelace@example.com"
    )
    assert ASCII_WHITESPACE == " \t\n\r\v\f"


def test_canonical_http_email_applies_the_ascii_policy() -> None:
    assert canonical_http_email("  Sales@Northwind.Example\t") == (
        "sales@northwind.example"
    )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("José@Example.COM", "must contain only ASCII characters"),
        ("   ", "must not be empty or whitespace-only"),
        ("ada example@example.com", "must not contain internal whitespace"),
        ("not-an-email", "must be a valid email address"),
        (
            f"{'a' * 64}@{'b' * (EMAIL_MAX_LENGTH - 64)}.com",
            f"must be at most {EMAIL_MAX_LENGTH} characters",
        ),
    ],
)
def test_canonical_http_email_rejects_invalid_values(value: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        canonical_http_email(value)


def test_customer_and_seller_http_email_share_the_same_policy() -> None:
    customer = CustomerCreate(
        first_name="Ada",
        last_name="Lovelace",
        email="  Ada.Lovelace@Example.COM  ",
    )
    seller = SellerCreate(
        business_name="Northwind Traders",
        email="  Ada.Lovelace@Example.COM  ",
    )

    assert customer.email == seller.email == "ada.lovelace@example.com"
