"""Seller request and response schemas."""

from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from marketplace.common.email import canonical_http_email
from marketplace.sellers.models import BUSINESS_NAME_MAX_LENGTH


def _canonical_business_name(value: str) -> str:
    """Trim a seller business name and reject blank, null, or oversized values."""
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("must not be empty or whitespace-only")
    if "\x00" in trimmed:
        raise ValueError("must not contain a null character")
    if len(trimmed) > BUSINESS_NAME_MAX_LENGTH:
        raise ValueError(f"must be at most {BUSINESS_NAME_MAX_LENGTH} characters")
    return trimmed


class SellerCreate(BaseModel):
    """Validated payload for creating a seller."""

    model_config = ConfigDict(extra="forbid")

    business_name: str = Field(
        title="Business name",
        description="Seller business name. Surrounding whitespace is removed.",
        examples=["Northwind Traders"],
    )
    email: str = Field(
        title="Email",
        description=(
            "ASCII email address stored in canonical lowercase form. "
            "Syntax is checked without DNS lookups."
        ),
        examples=["sales@northwind.example"],
    )

    @field_validator("business_name")
    @classmethod
    def normalize_business_name(cls, value: str) -> str:
        """Trim surrounding whitespace and enforce the seller business name rules."""
        return _canonical_business_name(value)

    @field_validator("email")
    @classmethod
    def normalize_and_validate_email(cls, value: str) -> str:
        """Apply the ASCII-only canonical email policy."""
        return canonical_http_email(value)


class SellerResponse(BaseModel):
    """Seller representation returned by the HTTP API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(
        title="Seller ID",
        description="Database-generated seller identifier.",
    )
    business_name: str = Field(title="Business name", examples=["Northwind Traders"])
    email: str = Field(title="Email", examples=["sales@northwind.example"])
    created_at: AwareDatetime = Field(
        title="Created at",
        description="Timezone-aware timestamp generated when the seller was stored.",
    )
