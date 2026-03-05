"""Update California and Illinois jurisdictions as active scraper sources

Revision ID: 006
Revises: 005
Create Date: 2026-03-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "006"
down_revision: str = "005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'active',
            tier = 1,
            data_source_type = 'rest_api',
            has_images = false,
            portal_url = 'https://calico.sos.ca.gov',
            notes = 'REST API via Azure API Management (calico.sos.ca.gov/cbc/v1). Requires Ocp-Apim-Subscription-Key. Alphabetical prefix enumeration.'
        WHERE code = 'CA'
    """)

    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'active',
            tier = 2,
            data_source_type = 'browser_scrape',
            has_images = false,
            portal_url = 'https://apps.ilsos.gov/uccsearch/',
            notes = 'Browser-based scraping via camoufox (reCAPTCHA v3). Organization debtor search with prefix enumeration.'
        WHERE code = 'IL'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'planned',
            tier = 1,
            data_source_type = 'unknown',
            has_images = false,
            portal_url = NULL,
            notes = NULL
        WHERE code = 'CA'
    """)

    op.execute("""
        UPDATE jurisdictions
        SET scraper_status = 'planned',
            tier = 2,
            data_source_type = 'unknown',
            has_images = false,
            portal_url = NULL,
            notes = NULL
        WHERE code = 'IL'
    """)
