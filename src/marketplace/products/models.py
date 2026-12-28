"""Product ORM mapping."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from marketplace.common.email import ASCII_WHITESPACE_SQL
from marketplace.db.base import Base

PRODUCT_NAME_MAX_LENGTH = 200
PRICE_PRECISION = 12
PRICE_SCALE = 2
PRICE_MAX = Decimal("9999999999.99")
PRICE_POSITIVE_SQL = "price > 0 AND price <= 9999999999.99"


class Product(Base):
    """Persisted marketplace product owned by one seller."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(
            f"btrim(name, {ASCII_WHITESPACE_SQL}) <> ''",
            name="name_not_blank",
        ),
        CheckConstraint(PRICE_POSITIVE_SQL, name="price_positive"),
        Index("ix_products_seller_id", "seller_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    seller_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("marketplace.sellers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(PRODUCT_NAME_MAX_LENGTH), nullable=False)
    price: Mapped[Decimal] = mapped_column(
        Numeric(PRICE_PRECISION, PRICE_SCALE),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
