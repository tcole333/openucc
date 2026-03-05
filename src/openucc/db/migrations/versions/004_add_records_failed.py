"""Add records_failed column to scrape_runs

Revision ID: 004
Revises: 003
Create Date: 2026-03-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "004"
down_revision: str = "003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("scrape_runs", sa.Column("records_failed", sa.Integer(), server_default="0"))


def downgrade() -> None:
    op.drop_column("scrape_runs", "records_failed")
