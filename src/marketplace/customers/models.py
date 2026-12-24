"""Customer ORM mapping and email normalization."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from marketplace.common.email import (
    ASCII_WHITESPACE,
    ASCII_WHITESPACE_SQL,
    EMAIL_MAX_LENGTH,
    canonical_email_sql,
    normalize_email,
)
from marketplace.db.base import Base

NAME_MAX_LENGTH = 100

# Re-exported so existing customer imports keep working.
__all__ = [
    "ASCII_WHITESPACE",
    "ASCII_WHITESPACE_SQL",
    "EMAIL_MAX_LENGTH",
    "NAME_MAX_LENGTH",
    "Customer",
    "normalize_email",
]


def _blank_name_sql(column: str) -> str:
    return f"btrim({column}, {ASCII_WHITESPACE_SQL}) <> ''"


class Customer(Base):
    """Persisted marketplace customer."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint(_blank_name_sql("first_name"), name="first_name_not_blank"),
        CheckConstraint(_blank_name_sql("last_name"), name="last_name_not_blank"),
        CheckConstraint(
            f"btrim(email, {ASCII_WHITESPACE_SQL}) <> ''",
            name="email_not_blank",
        ),
        CheckConstraint(canonical_email_sql(), name="email_canonical"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    first_name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    last_name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    email: Mapped[str] = mapped_column(String(EMAIL_MAX_LENGTH), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        """Store a trimmed lowercase email."""
        return normalize_email(value)
