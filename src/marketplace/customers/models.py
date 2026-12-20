"""Customer ORM mapping and email normalization."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from marketplace.db.base import Base

# Space, tab, line feed, vertical tab, form feed, and carriage return.
ASCII_WHITESPACE = " \t\n\r\v\f"
ASCII_WHITESPACE_SQL = "' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"
EMAIL_MAX_LENGTH = 254
NAME_MAX_LENGTH = 100


def normalize_email(value: str) -> str:
    """Trim ASCII whitespace and lowercase an ASCII email address."""
    return value.strip(ASCII_WHITESPACE).lower()


def _blank_name_sql(column: str) -> str:
    return f"btrim({column}, {ASCII_WHITESPACE_SQL}) <> ''"


def _canonical_email_sql() -> str:
    return (
        f"email = btrim(email, {ASCII_WHITESPACE_SQL}) "
        'AND email = lower(email COLLATE "C") '
        "AND octet_length(email) = char_length(email)"
    )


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
        CheckConstraint(_canonical_email_sql(), name="email_canonical"),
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
