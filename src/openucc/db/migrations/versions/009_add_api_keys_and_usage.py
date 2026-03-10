"""Add API key auth and daily usage rollups

Revision ID: 009
Revises: 008
Create Date: 2026-03-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "009"
down_revision: str = "008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "api_keys",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("display_prefix", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("daily_quota", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("key_hash"),
        sa.UniqueConstraint("display_prefix"),
    )
    op.create_index("ix_api_key_active", "api_keys", ["is_active"])

    op.create_table(
        "api_usage_daily",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("api_key_id", sa.BigInteger(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("route_pattern", sa.String(length=255), nullable=False),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("status_class", sa.String(length=4), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "api_key_id",
            "day",
            "route_pattern",
            "method",
            "status_class",
            name="uq_api_usage_daily_rollup",
        ),
    )
    op.create_index("ix_api_usage_daily_api_key_day", "api_usage_daily", ["api_key_id", "day"])


def downgrade() -> None:
    op.drop_index("ix_api_usage_daily_api_key_day", table_name="api_usage_daily")
    op.drop_table("api_usage_daily")
    op.drop_index("ix_api_key_active", table_name="api_keys")
    op.drop_table("api_keys")
