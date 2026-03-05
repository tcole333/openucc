"""Add pg_trgm indexes for fuzzy name search

Revision ID: 005
Revises: 004
Create Date: 2026-03-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "005"
down_revision: str = "004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_debtor_name_trgm "
        "ON ucc_debtors USING gin (name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_sp_name_trgm "
        "ON ucc_secured_parties USING gin (name gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sp_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_debtor_name_trgm")
