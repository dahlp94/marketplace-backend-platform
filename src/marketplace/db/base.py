"""Shared SQLAlchemy metadata for marketplace tables."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

MARKETPLACE_SCHEMA = "marketplace"

# column_0_N_name joins every constrained column with "_", in column order.
# constraint_name has no default: CheckConstraint must be constructed with a name.
NAMING_CONVENTION: dict[str, str] = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for future marketplace ORM models."""

    metadata = MetaData(
        schema=MARKETPLACE_SCHEMA,
        naming_convention=NAMING_CONVENTION,
    )


def register_models() -> None:
    """Import ORM modules so their tables attach to Base.metadata.

    Alembic calls this before reading metadata. This does not scan packages
    or create tables.
    """
    from marketplace.customers import models as customer_models
    from marketplace.products import models as product_models
    from marketplace.sellers import models as seller_models

    customer_models.Customer
    seller_models.Seller
    product_models.Product
