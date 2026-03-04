"""Update FL and NM jurisdiction records to active status

Revision ID: 002
Revises: 001
Create Date: 2026-03-04
"""
from collections.abc import Sequence

from alembic import op

revision: str = "002"
down_revision: str = "001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'active',
            tier = 1,
            data_source_type = 'sftp_bulk',
            notes = 'FLR (Federal Lien Registration) via SFTP bulk download. Fixed-width ASCII. ~50K filings. ~99%% IRS liens. Commercial UCC at floridaucc.com (separate system).'
        WHERE code = 'FL'
    """)

    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'active',
            tier = 1,
            data_source_type = 'rest_api',
            has_images = true,
            notes = 'REST API at enterprise.sos.nm.gov. Azure WAF requires 4s rate limit. Alphabetical prefix crawl. Has image downloads.'
        WHERE code = 'NM'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'planned',
            tier = 1,
            data_source_type = 'sftp_bulk',
            notes = 'SFTP bulk download (federal liens). Commercial UCC via floridaucc.com TBD.'
        WHERE code = 'FL'
    """)

    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'planned',
            tier = 2,
            data_source_type = 'rest_api',
            has_images = false,
            notes = 'REST API with Azure WAF. 4s rate limit.'
        WHERE code = 'NM'
    """)
