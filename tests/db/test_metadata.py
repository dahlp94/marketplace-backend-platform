"""Shared metadata, schema, and constraint naming."""

import pytest
from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Table,
    UniqueConstraint,
)
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import DeclarativeBase

from marketplace.db.base import (
    MARKETPLACE_SCHEMA,
    NAMING_CONVENTION,
    Base,
    register_models,
)


def _probe_metadata() -> MetaData:
    return MetaData(
        schema=Base.metadata.schema,
        naming_convention=Base.metadata.naming_convention,
    )


def test_base_uses_one_marketplace_metadata_collection() -> None:
    register_models()
    register_models()

    assert issubclass(Base, DeclarativeBase)
    assert Base.metadata is Base.registry.metadata
    assert Base.metadata.schema == MARKETPLACE_SCHEMA
    assert Base.metadata.naming_convention == NAMING_CONVENTION
    assert "marketplace.customers" in Base.metadata.tables
    assert "marketplace.sellers" in Base.metadata.tables
    assert "marketplace.products" in Base.metadata.tables
    assert list(Base.metadata.tables).count("marketplace.customers") == 1
    assert list(Base.metadata.tables).count("marketplace.sellers") == 1
    assert list(Base.metadata.tables).count("marketplace.products") == 1


def test_primary_key_name_uses_the_table() -> None:
    table = Table(
        "orders",
        _probe_metadata(),
        Column("id", Integer, primary_key=True),
        Column("buyer_id", Integer, primary_key=True),
    )

    assert table.schema == MARKETPLACE_SCHEMA
    assert table.primary_key.name == "pk_orders"


def test_multi_column_names_are_deterministic() -> None:
    metadata = _probe_metadata()
    Table(
        "orders",
        metadata,
        Column("order_id", Integer, primary_key=True),
        Column("sku_id", Integer, primary_key=True),
    )
    lines = Table(
        "order_lines",
        metadata,
        Column("order_id", Integer),
        Column("sku_id", Integer),
        Column("warehouse_id", Integer),
        ForeignKeyConstraint(
            ["order_id", "sku_id"],
            ["orders.order_id", "orders.sku_id"],
        ),
        UniqueConstraint("sku_id", "warehouse_id"),
        Index(None, "order_id", "sku_id"),
    )

    foreign_key = next(
        constraint
        for constraint in lines.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    )
    unique = next(
        constraint
        for constraint in lines.constraints
        if isinstance(constraint, UniqueConstraint)
    )
    index = next(iter(lines.indexes))

    assert foreign_key.name == "fk_order_lines_order_id_sku_id_orders"
    assert unique.name == "uq_order_lines_sku_id_warehouse_id"
    assert index.name == "ix_order_lines_order_id_sku_id"
    assert "orders" not in Base.metadata.tables
    assert "marketplace.order_lines" not in Base.metadata.tables


def test_check_constraint_requires_and_uses_an_explicit_name() -> None:
    named = Table(
        "products",
        _probe_metadata(),
        Column("price", Integer),
        CheckConstraint("price > 0", name="price_positive"),
    )
    check = next(
        constraint
        for constraint in named.constraints
        if isinstance(constraint, CheckConstraint)
    )

    assert check.name == "ck_products_price_positive"

    with pytest.raises(InvalidRequestError, match="explicitly named"):
        Table(
            "products",
            _probe_metadata(),
            Column("price", Integer),
            CheckConstraint("price > 0"),
        )

    register_models()
    registered = Base.metadata.tables["marketplace.products"]
    assert named is not registered
    assert "products" not in Base.metadata.tables
