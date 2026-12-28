"""Product request and response schemas."""

import re
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_serializer,
    field_validator,
)

from marketplace.products.models import PRICE_MAX, PRODUCT_NAME_MAX_LENGTH

# Plain ASCII amounts: optional 1-2 fractional digits, at most 10 integer digits.
_PRICE_PATTERN = re.compile(r"^(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,2})?$")
_PRICE_OPENAPI_PATTERN = (
    r"^(?:[1-9][0-9]{0,9}(?:\.[0-9]{1,2})?|0\.(?:0[1-9]|[1-9][0-9]?))$"
)
_PRICE_DESCRIPTION = (
    "USD amount as a JSON string. Use ASCII digits, an optional one or two "
    "fractional digits, and no signs, whitespace, or currency symbols. "
    "This API stores a single currency."
)


def _canonical_product_name(value: str) -> str:
    """Trim a product name and reject blank, null, or oversized values."""
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("must not be empty or whitespace-only")
    if "\x00" in trimmed:
        raise ValueError("must not contain a null character")
    if len(trimmed) > PRODUCT_NAME_MAX_LENGTH:
        raise ValueError(f"must be at most {PRODUCT_NAME_MAX_LENGTH} characters")
    return trimmed


def parse_usd_price(value: object) -> Decimal:
    """Parse a JSON price string into an exact Decimal amount."""
    if not isinstance(value, str):
        raise ValueError("must be a JSON string containing a plain decimal amount")
    if not value.isascii() or _PRICE_PATTERN.fullmatch(value) is None:
        raise ValueError("must be a plain positive decimal amount")
    amount = Decimal(value)
    if amount <= 0:
        raise ValueError("must be greater than zero")
    if amount > PRICE_MAX:
        raise ValueError(f"must be at most {PRICE_MAX}")
    return amount


UsdPrice = Annotated[
    Decimal,
    WithJsonSchema(
        {
            "type": "string",
            "title": "Price",
            "description": _PRICE_DESCRIPTION,
            "examples": ["19.99", "0.01", "9999999999.99"],
            "pattern": _PRICE_OPENAPI_PATTERN,
            "minLength": 1,
            "maxLength": 13,
        }
    ),
]


class ProductCreate(BaseModel):
    """Validated payload for creating a product."""

    model_config = ConfigDict(extra="forbid")

    seller_id: UUID = Field(
        title="Seller ID",
        description="Identifier of the existing seller that owns this product.",
    )
    name: str = Field(
        title="Name",
        description="Product name. Surrounding whitespace is removed.",
        examples=["Ceramic Mug"],
    )
    price: UsdPrice = Field(
        title="Price",
        description=_PRICE_DESCRIPTION,
        examples=["19.99"],
    )

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        """Trim surrounding whitespace and enforce the product name rules."""
        return _canonical_product_name(value)

    @field_validator("price", mode="before")
    @classmethod
    def validate_price(cls, value: object) -> Decimal:
        """Accept only a plain decimal string and convert it to Decimal."""
        return parse_usd_price(value)


class ProductResponse(BaseModel):
    """Product representation returned by the HTTP API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(
        title="Product ID",
        description="Database-generated product identifier.",
    )
    seller_id: UUID = Field(
        title="Seller ID",
        description="Identifier of the seller that owns this product.",
    )
    name: str = Field(title="Name", examples=["Ceramic Mug"])
    price: UsdPrice = Field(
        title="Price",
        description=(
            "USD amount serialized as a decimal string with exactly two "
            "fractional digits."
        ),
        examples=["19.99"],
    )
    created_at: AwareDatetime = Field(
        title="Created at",
        description="Timezone-aware timestamp generated when the product was stored.",
    )

    @field_serializer("price", when_used="json")
    def serialize_price(self, price: Decimal) -> str:
        """Emit the stored amount with exactly two fractional digits."""
        return format(price, ".2f")
