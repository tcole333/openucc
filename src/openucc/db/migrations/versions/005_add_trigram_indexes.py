"""Add name_normalized column and pg_trgm indexes for fuzzy search

Revision ID: 005
Revises: 004
Create Date: 2026-03-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "005"
down_revision: str = "004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Add name_normalized column to both tables
    op.add_column("ucc_debtors", sa.Column("name_normalized", sa.Text(), nullable=True))
    op.add_column("ucc_secured_parties", sa.Column("name_normalized", sa.Text(), nullable=True))

    # Backfill with SQL approximation: lowercase + strip punctuation
    # New data gets full Python normalization via the loader
    op.execute(
        "UPDATE ucc_debtors SET name_normalized = "
        "TRIM(regexp_replace(lower(regexp_replace(name, '[.,;:!?\"()\\[\\]{}]', ' ', 'g')), '\\s+', ' ', 'g'))"
    )
    op.execute(
        "UPDATE ucc_secured_parties SET name_normalized = "
        "TRIM(regexp_replace(lower(regexp_replace(name, '[.,;:!?\"()\\[\\]{}]', ' ', 'g')), '\\s+', ' ', 'g'))"
    )

    # Create pg_trgm extension and GIN indexes on name_normalized
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_debtor_name_trgm "
        "ON ucc_debtors USING gin (name_normalized gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_sp_name_trgm "
        "ON ucc_secured_parties USING gin (name_normalized gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sp_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_debtor_name_trgm")
    op.drop_column("ucc_secured_parties", "name_normalized")
    op.drop_column("ucc_debtors", "name_normalized")
