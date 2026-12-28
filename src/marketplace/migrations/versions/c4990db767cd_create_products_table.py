"""create products table

Revision ID: c4990db767cd
Revises: c8a3f17e4b20
Create Date: 2026-12-24 09:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4990db767cd"
down_revision: str | Sequence[str] | None = "c8a3f17e4b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASCII_WHITESPACE_SQL = "' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"


def upgrade() -> None:
    """Create marketplace.products and grant application read and insert access."""
    op.create_table(
        "products",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("seller_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"btrim(name, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_products_name_not_blank"),
        ),
        sa.CheckConstraint(
            "price > 0 AND price <= 9999999999.99",
            name=op.f("ck_products_price_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["seller_id"],
            ["marketplace.sellers.id"],
            name="fk_products_seller_id_sellers",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_products"),
        schema="marketplace",
    )
    op.create_index(
        op.f("ix_products_seller_id"),
        "products",
        ["seller_id"],
        unique=False,
        schema="marketplace",
    )
    op.execute("GRANT SELECT, INSERT ON TABLE marketplace.products TO marketplace_app")


def downgrade() -> None:
    """Drop marketplace.products and leave customers and sellers in place."""
    op.drop_index(
        op.f("ix_products_seller_id"),
        table_name="products",
        schema="marketplace",
    )
    op.drop_table("products", schema="marketplace")
