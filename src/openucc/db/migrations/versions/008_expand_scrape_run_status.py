"""Expand scrape run status column for completed_with_errors

Revision ID: 008
Revises: 007
Create Date: 2026-03-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "008"
down_revision: str = "007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("scrape_runs", "status", type_=sa.String(length=40))


def downgrade() -> None:
    op.alter_column("scrape_runs", "status", type_=sa.String(length=20))
