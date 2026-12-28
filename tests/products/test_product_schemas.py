"""Product request validation and response construction."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from marketplace.products.models import PRODUCT_NAME_MAX_LENGTH, Product
from marketplace.products.schemas import ProductCreate, ProductResponse, parse_usd_price

_SELLER_ID = uuid4()


def _payload(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "seller_id": str(_SELLER_ID),
        "name": "Ceramic Mug",
        "price": "19.99",
    }
    values.update(overrides)
    return values


def test_product_create_trims_unicode_names_and_parses_decimal_prices() -> None:
    payload = ProductCreate.model_validate(
        _payload(name="  Taza de café  ", price="19.9")
    )

    assert payload.seller_id == _SELLER_ID
    assert payload.name == "Taza de café"
    assert payload.price == Decimal("19.9")
    assert isinstance(payload.price, Decimal)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("19", Decimal("19")),
        ("19.9", Decimal("19.9")),
        ("19.99", Decimal("19.99")),
        ("0.01", Decimal("0.01")),
        ("9999999999.99", Decimal("9999999999.99")),
    ],
)
def test_product_create_accepts_valid_monetary_boundaries(
    raw: str,
    expected: Decimal,
) -> None:
    payload = ProductCreate.model_validate(_payload(price=raw))

    assert payload.price == expected
    assert parse_usd_price(raw) == expected


@pytest.mark.parametrize(
    "price",
    [
        19,
        19.99,
        True,
        False,
        None,
        "0",
        "0.00",
        "-19.99",
        "+19.99",
        "19.990",
        "19.999",
        "1e2",
        "1E2",
        "NaN",
        "Infinity",
        "-Infinity",
        " 19.99",
        "19.99 ",
        "$19.99",
        "19,99",
        "19.",
        ".99",
        "01.00",
        "10000000000.00",
        "9999999999.999",
        "",
    ],
)
def test_product_create_rejects_invalid_monetary_inputs(price: object) -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(_payload(price=price))


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_product_create_rejects_blank_names(value: str) -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(_payload(name=value))


def test_product_create_rejects_embedded_null_and_oversized_names() -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(_payload(name="Cer\x00amic"))
    ProductCreate.model_validate(_payload(name="N" * PRODUCT_NAME_MAX_LENGTH))
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(_payload(name="N" * (PRODUCT_NAME_MAX_LENGTH + 1)))


def test_product_create_rejects_malformed_seller_ids() -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(_payload(seller_id="not-a-uuid"))


@pytest.mark.parametrize(
    "extra",
    [
        {"id": str(uuid4())},
        {"created_at": datetime.now(UTC).isoformat()},
        {"inventory": 4},
        {"currency": "USD"},
        {"owner_id": str(uuid4())},
    ],
)
def test_product_create_rejects_unknown_fields(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate({**_payload(), **extra})


@pytest.mark.parametrize(
    ("stored", "serialized"),
    [
        (Decimal("19"), "19.00"),
        (Decimal("19.9"), "19.90"),
        (Decimal("19.99"), "19.99"),
        (Decimal("0.01"), "0.01"),
        (Decimal("9999999999.99"), "9999999999.99"),
    ],
)
def test_product_response_serializes_price_with_two_fractional_digits(
    stored: Decimal,
    serialized: str,
) -> None:
    product = Product(seller_id=_SELLER_ID, name="Ceramic Mug", price=stored)
    product.id = uuid4()
    product.created_at = datetime.now(UTC)

    response = ProductResponse.model_validate(product)
    dumped = response.model_dump(mode="json")

    assert response.id == product.id
    assert response.seller_id == _SELLER_ID
    assert response.name == "Ceramic Mug"
    assert response.price == stored
    assert isinstance(response.price, Decimal)
    assert dumped["price"] == serialized
    assert response.created_at.tzinfo is not None
