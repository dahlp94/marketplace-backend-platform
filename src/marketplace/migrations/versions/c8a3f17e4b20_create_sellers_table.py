"""create sellers table

Revision ID: c8a3f17e4b20
Revises: b7e4c19a2d80
Create Date: 2026-12-21 08:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8a3f17e4b20"
down_revision: str | Sequence[str] | None = "b7e4c19a2d80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASCII_WHITESPACE_SQL = "' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"


def upgrade() -> None:
    """Create marketplace.sellers and grant application read and insert access."""
    op.create_table(
        "sellers",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("business_name", sa.String(length=150), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"btrim(business_name, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_sellers_business_name_not_blank"),
        ),
        sa.CheckConstraint(
            f"btrim(email, {_ASCII_WHITESPACE_SQL}) <> ''",
            name=op.f("ck_sellers_email_not_blank"),
        ),
        sa.CheckConstraint(
            (
                f"email = btrim(email, {_ASCII_WHITESPACE_SQL}) "
                'AND email = lower(email COLLATE "C") '
                "AND octet_length(email) = char_length(email)"
            ),
            name=op.f("ck_sellers_email_canonical"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sellers"),
        sa.UniqueConstraint("email", name="uq_sellers_email"),
        schema="marketplace",
    )
    op.execute("GRANT SELECT, INSERT ON TABLE marketplace.sellers TO marketplace_app")


def downgrade() -> None:
    """Drop marketplace.sellers and leave customers and the schema in place."""
    op.drop_table("sellers", schema="marketplace")
