"""Seller metadata, email normalization, and constraint names."""

from sqlalchemy import CheckConstraint, String, UniqueConstraint, Uuid

from marketplace.common.email import EMAIL_MAX_LENGTH
from marketplace.db.base import MARKETPLACE_SCHEMA, Base, register_models
from marketplace.sellers.models import BUSINESS_NAME_MAX_LENGTH, Seller


def _sellers_table():
    register_models()
    return Base.metadata.tables["marketplace.sellers"]


def test_register_models_includes_sellers() -> None:
    register_models()
    first = set(Base.metadata.tables)
    register_models()

    assert first == set(Base.metadata.tables)
    assert "marketplace.sellers" in Base.metadata.tables
    assert "marketplace.customers" in Base.metadata.tables


def test_seller_table_uses_marketplace_schema_and_named_constraints() -> None:
    table = _sellers_table()
    checks = {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    unique = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    )

    assert table.schema == MARKETPLACE_SCHEMA
    assert table.name == "sellers"
    assert table.primary_key.name == "pk_sellers"
    assert unique.name == "uq_sellers_email"
    assert checks == {
        "ck_sellers_business_name_not_blank",
        "ck_sellers_email_not_blank",
        "ck_sellers_email_canonical",
    }
    assert table.indexes == set()
    assert table.foreign_keys == set()


def test_seller_columns_match_the_persistence_contract() -> None:
    table = _sellers_table()

    assert isinstance(table.c.id.type, Uuid)
    assert table.c.id.primary_key
    assert table.c.id.server_default is not None
    assert "gen_random_uuid()" in str(table.c.id.server_default.arg)
    assert isinstance(table.c.business_name.type, String)
    assert table.c.business_name.type.length == BUSINESS_NAME_MAX_LENGTH
    assert table.c.business_name.nullable is False
    assert table.c.email.type.length == EMAIL_MAX_LENGTH
    assert table.c.email.nullable is False
    assert table.c.created_at.nullable is False
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    assert "now()" in str(table.c.created_at.server_default.arg)


def test_seller_email_normalization_trims_ascii_whitespace_and_lowercases() -> None:
    seller = Seller(
        business_name="Northwind Traders",
        email="\t Sales@Northwind.Example\r\n",
    )
    seller.email = "  ORDERS@Northwind.Example  "

    assert seller.email == "orders@northwind.example"


def test_unicode_business_names_are_accepted_by_the_orm_mapping() -> None:
    seller = Seller(
        business_name="Café Müller",
        email="cafe.muller@example.com",
    )

    assert seller.business_name == "Café Müller"
