"""Seller ORM mapping and email normalization."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from marketplace.common.email import (
    ASCII_WHITESPACE_SQL,
    EMAIL_MAX_LENGTH,
    canonical_email_sql,
    normalize_email,
)
from marketplace.db.base import Base

BUSINESS_NAME_MAX_LENGTH = 150


class Seller(Base):
    """Persisted marketplace seller."""

    __tablename__ = "sellers"
    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint(
            f"btrim(business_name, {ASCII_WHITESPACE_SQL}) <> ''",
            name="business_name_not_blank",
        ),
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
    business_name: Mapped[str] = mapped_column(
        String(BUSINESS_NAME_MAX_LENGTH),
        nullable=False,
    )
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
