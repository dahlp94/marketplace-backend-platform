"""Customer metadata, email normalization, and constraint names."""

from sqlalchemy import CheckConstraint, String, UniqueConstraint, Uuid

from marketplace.customers.models import (
    ASCII_WHITESPACE,
    EMAIL_MAX_LENGTH,
    NAME_MAX_LENGTH,
    Customer,
    normalize_email,
)
from marketplace.db.base import MARKETPLACE_SCHEMA, Base, register_models


def _customers_table():
    register_models()
    return Base.metadata.tables["marketplace.customers"]


def test_register_models_is_repeatable() -> None:
    register_models()
    first = set(Base.metadata.tables)
    register_models()

    assert first == set(Base.metadata.tables)
    assert "marketplace.customers" in Base.metadata.tables


def test_customer_table_uses_marketplace_schema_and_named_constraints() -> None:
    table = _customers_table()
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
    assert table.name == "customers"
    assert table.primary_key.name == "pk_customers"
    assert unique.name == "uq_customers_email"
    assert checks == {
        "ck_customers_first_name_not_blank",
        "ck_customers_last_name_not_blank",
        "ck_customers_email_not_blank",
        "ck_customers_email_canonical",
    }
    assert table.indexes == set()


def test_customer_columns_match_the_persistence_contract() -> None:
    table = _customers_table()

    assert isinstance(table.c.id.type, Uuid)
    assert table.c.id.primary_key
    assert table.c.id.server_default is not None
    assert "gen_random_uuid()" in str(table.c.id.server_default.arg)
    assert isinstance(table.c.first_name.type, String)
    assert table.c.first_name.type.length == NAME_MAX_LENGTH
    assert table.c.first_name.nullable is False
    assert table.c.last_name.type.length == NAME_MAX_LENGTH
    assert table.c.last_name.nullable is False
    assert table.c.email.type.length == EMAIL_MAX_LENGTH
    assert table.c.email.nullable is False
    assert table.c.created_at.nullable is False
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    assert "now()" in str(table.c.created_at.server_default.arg)


def test_email_normalization_trims_ascii_whitespace_and_lowercases() -> None:
    raw = "\t Ada.Lovelace@Example.COM\r\n"

    assert normalize_email(raw) == "ada.lovelace@example.com"
    customer = Customer(
        first_name="Ada",
        last_name="Lovelace",
        email=raw,
    )
    customer.email = "  GRACE@Example.COM  "

    assert customer.email == "grace@example.com"
    assert ASCII_WHITESPACE == " \t\n\r\v\f"


def test_unicode_names_are_accepted_by_the_orm_mapping() -> None:
    customer = Customer(
        first_name="José",
        last_name="García",
        email="jose.garcia@example.com",
    )

    assert customer.first_name == "José"
    assert customer.last_name == "García"
