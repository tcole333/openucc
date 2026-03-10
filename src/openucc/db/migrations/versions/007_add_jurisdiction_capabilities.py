"""Add truthful scraper capability metadata to jurisdictions

Revision ID: 007
Revises: 006
Create Date: 2026-03-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "007"
down_revision: str = "006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "jurisdictions",
        sa.Column("implementation_status", sa.String(20), server_default="experimental"),
    )
    op.add_column(
        "jurisdictions",
        sa.Column("coverage_level", sa.String(20), server_default="partial"),
    )
    op.add_column("jurisdictions", sa.Column("coverage_notes", sa.Text()))
    op.add_column(
        "jurisdictions",
        sa.Column("supports_incremental", sa.Boolean(), server_default=sa.text("false")),
    )
    op.add_column(
        "jurisdictions",
        sa.Column("supports_individual_debtors", sa.Boolean(), server_default=sa.text("false")),
    )
    op.add_column("jurisdictions", sa.Column("enumeration_strategy", sa.String(30)))
    op.add_column(
        "jurisdictions",
        sa.Column("validation_level", sa.String(20), server_default="fixtures"),
    )

    op.execute(
        """
        UPDATE jurisdictions
        SET implementation_status = CASE
                WHEN code = 'CA' THEN 'blocked'
                WHEN scraper_status = 'active' THEN 'experimental'
                ELSE 'experimental'
            END,
            coverage_level = 'partial',
            validation_level = 'fixtures'
        """
    )


def downgrade() -> None:
    op.drop_column("jurisdictions", "validation_level")
    op.drop_column("jurisdictions", "enumeration_strategy")
    op.drop_column("jurisdictions", "supports_individual_debtors")
    op.drop_column("jurisdictions", "supports_incremental")
    op.drop_column("jurisdictions", "coverage_notes")
    op.drop_column("jurisdictions", "coverage_level")
    op.drop_column("jurisdictions", "implementation_status")
