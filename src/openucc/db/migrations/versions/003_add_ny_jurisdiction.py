"""Add New York jurisdiction as active web_scrape source

Revision ID: 003
Revises: 002
Create Date: 2026-03-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "003"
down_revision: str = "002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'active',
            tier = 2,
            data_source_type = 'web_scrape',
            has_images = true,
            notes = 'HTML scraping via appext20.dos.ny.gov. Standard Debtor Search (no CAPTCHA). Alphabetical prefix enumeration, 10 result cap per query. Free document images.'
        WHERE code = 'NY'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'planned',
            tier = 2,
            data_source_type = 'unknown',
            has_images = false,
            notes = 'Oracle PL/SQL web app at appext20.dos.ny.gov.'
        WHERE code = 'NY'
    """)
