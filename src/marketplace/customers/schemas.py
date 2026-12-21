"""Customer request and response schemas."""

from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from marketplace.customers.models import (
    EMAIL_MAX_LENGTH,
    NAME_MAX_LENGTH,
    normalize_email,
)


def _canonical_name(value: str) -> str:
    """Trim a customer name and reject blank, null, or oversized values."""
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("must not be empty or whitespace-only")
    if "\x00" in trimmed:
        raise ValueError("must not contain a null character")
    if len(trimmed) > NAME_MAX_LENGTH:
        raise ValueError(f"must be at most {NAME_MAX_LENGTH} characters")
    return trimmed


def _canonical_customer_email(value: str) -> str:
    """Reject non-ASCII input, then normalize and validate a customer email."""
    if not value.isascii():
        raise ValueError("must contain only ASCII characters")
    canonical = normalize_email(value)
    if not canonical:
        raise ValueError("must not be empty or whitespace-only")
    if len(canonical) > EMAIL_MAX_LENGTH:
        raise ValueError(f"must be at most {EMAIL_MAX_LENGTH} characters")
    if any(character.isspace() for character in canonical):
        raise ValueError("must not contain internal whitespace")
    try:
        validate_email(canonical, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("must be a valid email address") from exc
    return canonical


class CustomerCreate(BaseModel):
    """Validated payload for creating a customer."""

    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(
        title="First name",
        description="Customer given name. Surrounding whitespace is removed.",
        examples=["Ada"],
    )
    last_name: str = Field(
        title="Last name",
        description="Customer family name. Surrounding whitespace is removed.",
        examples=["Lovelace"],
    )
    email: str = Field(
        title="Email",
        description=(
            "ASCII email address stored in canonical lowercase form. "
            "Syntax is checked without DNS lookups."
        ),
        examples=["ada.lovelace@example.com"],
    )

    @field_validator("first_name", "last_name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        """Trim surrounding whitespace and enforce the customer name rules."""
        return _canonical_name(value)

    @field_validator("email")
    @classmethod
    def normalize_and_validate_email(cls, value: str) -> str:
        """Apply the ASCII-only canonical email policy."""
        return _canonical_customer_email(value)


class CustomerResponse(BaseModel):
    """Customer representation returned by the HTTP API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(
        title="Customer ID",
        description="Database-generated customer identifier.",
    )
    first_name: str = Field(title="First name", examples=["Ada"])
    last_name: str = Field(title="Last name", examples=["Lovelace"])
    email: str = Field(title="Email", examples=["ada.lovelace@example.com"])
    created_at: AwareDatetime = Field(
        title="Created at",
        description="Timezone-aware timestamp generated when the customer was stored.",
    )
