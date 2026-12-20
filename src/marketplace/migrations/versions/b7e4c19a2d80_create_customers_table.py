"""create customers table

Revision ID: b7e4c19a2d80
Revises: f79ba87e0579
Create Date: 2026-12-19 17:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e4c19a2d80"
down_revision: str | Sequence[str] | None = "f79ba87e0579"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASCII_WHITESPACE_SQL = "' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"


def upgrade() -> None:
    """Create marketplace.customers and grant application read and insert access."""
    op.create_table(
        "customers",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("first_name", sa.String(length=100), nullable=False),
        sa.Column("last_name", sa.String(length=100), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"btrim(first_name, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_customers_first_name_not_blank"),
        ),
        sa.CheckConstraint(
            f"btrim(last_name, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_customers_last_name_not_blank"),
        ),
        sa.CheckConstraint(
            f"btrim(email, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_customers_email_not_blank"),
        ),
        sa.CheckConstraint(
            (
                f"email = btrim(email, {_ASCII_WHITESPACE_SQL}) "
                'AND email = lower(email COLLATE "C") '
                "AND octet_length(email) = char_length(email)"
            ),
            name=op.f("ck_customers_email_canonical"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_customers"),
        sa.UniqueConstraint("email", name="uq_customers_email"),
        schema="marketplace",
    )
    op.execute("GRANT SELECT, INSERT ON TABLE marketplace.customers TO marketplace_app")


def downgrade() -> None:
    """Drop marketplace.customers and leave the schema and version table in place."""
    op.drop_table("customers", schema="marketplace")
