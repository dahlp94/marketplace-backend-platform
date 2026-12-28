"""Product metadata, types, and constraint names."""

from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Numeric, String, Uuid

from marketplace.db.base import MARKETPLACE_SCHEMA, Base, register_models
from marketplace.products.models import (
    PRICE_PRECISION,
    PRICE_SCALE,
    PRODUCT_NAME_MAX_LENGTH,
    Product,
)


def _products_table():
    register_models()
    return Base.metadata.tables["marketplace.products"]


def test_register_models_includes_products() -> None:
    register_models()
    first = set(Base.metadata.tables)
    register_models()

    assert first == set(Base.metadata.tables)
    assert "marketplace.products" in Base.metadata.tables
    assert "marketplace.sellers" in Base.metadata.tables
    assert "marketplace.customers" in Base.metadata.tables


def test_product_table_uses_marketplace_schema_and_named_constraints() -> None:
    table = _products_table()
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    foreign_key = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    )
    index = next(iter(table.indexes))

    assert table.schema == MARKETPLACE_SCHEMA
    assert table.name == "products"
    assert table.primary_key.name == "pk_products"
    assert set(checks) == {
        "ck_products_name_not_blank",
        "ck_products_price_positive",
    }
    assert "price > 0" in checks["ck_products_price_positive"]
    assert "9999999999.99" in checks["ck_products_price_positive"]
    assert foreign_key.name == "fk_products_seller_id_sellers"
    assert foreign_key.ondelete == "RESTRICT"
    referred = next(iter(foreign_key.elements))
    assert referred.target_fullname == "marketplace.sellers.id"
    assert index.name == "ix_products_seller_id"
    assert [column.name for column in index.columns] == ["seller_id"]
    assert index.unique is False


def test_product_columns_match_the_persistence_contract() -> None:
    table = _products_table()

    assert isinstance(table.c.id.type, Uuid)
    assert table.c.id.primary_key
    assert table.c.id.server_default is not None
    assert "gen_random_uuid()" in str(table.c.id.server_default.arg)
    assert isinstance(table.c.seller_id.type, Uuid)
    assert table.c.seller_id.nullable is False
    assert isinstance(table.c.name.type, String)
    assert table.c.name.type.length == PRODUCT_NAME_MAX_LENGTH
    assert table.c.name.nullable is False
    assert isinstance(table.c.price.type, Numeric)
    assert table.c.price.type.precision == PRICE_PRECISION
    assert table.c.price.type.scale == PRICE_SCALE
    assert table.c.price.type.asdecimal is True
    assert table.c.price.nullable is False
    assert table.c.created_at.nullable is False
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    assert "now()" in str(table.c.created_at.server_default.arg)


def test_unicode_product_names_and_decimal_prices_are_accepted_by_the_orm() -> None:
    product = Product(
        name="Taza de café",
        price=Decimal("19.90"),
    )

    assert product.name == "Taza de café"
    assert product.price == Decimal("19.90")
