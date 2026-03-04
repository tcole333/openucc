"""Initial schema

Revision ID: 001
Revises: None
Create Date: 2026-03-04
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

revision: str = "001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Jurisdictions
    op.create_table(
        "jurisdictions",
        sa.Column("code", sa.String(5), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("tier", sa.Integer, nullable=False, server_default="3"),
        sa.Column("scraper_status", sa.String(20), server_default="planned"),
        sa.Column("data_source_type", sa.String(30)),
        sa.Column("portal_url", sa.Text),
        sa.Column("has_collateral", sa.Boolean, server_default="false"),
        sa.Column("has_images", sa.Boolean, server_default="false"),
        sa.Column("notes", sa.Text),
        sa.Column("last_successful_scrape", sa.DateTime(timezone=True)),
        sa.Column("total_filings", sa.BigInteger, server_default="0"),
    )

    # Filings
    op.create_table(
        "ucc_filings",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("jurisdiction", sa.String(5), nullable=False),
        sa.Column("filing_number", sa.String(50), nullable=False),
        sa.Column("filing_type", sa.String(30)),
        sa.Column("filing_type_detail", sa.Text),
        sa.Column("filing_category", sa.String(30)),
        sa.Column("filing_date", sa.Date),
        sa.Column("lapse_date", sa.Date),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("original_filing_number", sa.String(50)),
        sa.Column("master_document_id", sa.String(50)),
        sa.Column("image_url", sa.Text),
        sa.Column("source_url", sa.Text),
        sa.Column("raw_data", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("jurisdiction", "filing_number", name="uq_filing_jurisdiction_number"),
    )
    op.create_index("ix_filing_jurisdiction", "ucc_filings", ["jurisdiction"])
    op.create_index("ix_filing_date", "ucc_filings", ["filing_date"])
    op.create_index("ix_filing_status", "ucc_filings", ["status"])
    op.create_index("ix_filing_original", "ucc_filings", ["original_filing_number"])
    op.create_index("ix_filing_category", "ucc_filings", ["filing_category"])

    # Debtors
    op.create_table(
        "ucc_debtors",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("filing_id", sa.BigInteger, sa.ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("name_type", sa.String(20)),
        sa.Column("first_name", sa.String(100)),
        sa.Column("middle_name", sa.String(100)),
        sa.Column("last_name", sa.String(100)),
        sa.Column("suffix", sa.String(20)),
        sa.Column("organization_name", sa.String(500)),
        sa.Column("address_line1", sa.Text),
        sa.Column("address_line2", sa.Text),
        sa.Column("city", sa.String(100)),
        sa.Column("state", sa.String(50)),
        sa.Column("zip", sa.String(20)),
        sa.Column("country", sa.String(5), server_default="US"),
        sa.Column("record_status", sa.String(20), server_default="active"),
        sa.Column("source_id", sa.String(50)),
        sa.Column("name_tsv", TSVECTOR, sa.Computed("to_tsvector('simple', name)", persisted=True)),
    )
    op.create_index("ix_debtor_filing", "ucc_debtors", ["filing_id"])
    op.create_index("ix_debtor_name_tsv", "ucc_debtors", ["name_tsv"], postgresql_using="gin")

    # Secured Parties
    op.create_table(
        "ucc_secured_parties",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("filing_id", sa.BigInteger, sa.ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("name_type", sa.String(20)),
        sa.Column("first_name", sa.String(100)),
        sa.Column("middle_name", sa.String(100)),
        sa.Column("last_name", sa.String(100)),
        sa.Column("suffix", sa.String(20)),
        sa.Column("organization_name", sa.String(500)),
        sa.Column("address_line1", sa.Text),
        sa.Column("address_line2", sa.Text),
        sa.Column("city", sa.String(100)),
        sa.Column("state", sa.String(50)),
        sa.Column("zip", sa.String(20)),
        sa.Column("country", sa.String(5), server_default="US"),
        sa.Column("record_status", sa.String(20), server_default="active"),
        sa.Column("source_id", sa.String(50)),
        sa.Column("is_assignor", sa.Boolean, server_default="false"),
        sa.Column("name_tsv", TSVECTOR, sa.Computed("to_tsvector('simple', name)", persisted=True)),
    )
    op.create_index("ix_sp_filing", "ucc_secured_parties", ["filing_id"])
    op.create_index("ix_sp_name_tsv", "ucc_secured_parties", ["name_tsv"], postgresql_using="gin")

    # Collateral
    op.create_table(
        "ucc_collateral",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("filing_id", sa.BigInteger, sa.ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("additional_description", sa.Text),
        sa.Column("is_farm_product", sa.Boolean, server_default="false"),
        sa.Column("farm_product_all_years", sa.Boolean, server_default="false"),
        sa.Column("description_tsv", TSVECTOR, sa.Computed("to_tsvector('english', description)", persisted=True)),
    )
    op.create_index("ix_collateral_filing", "ucc_collateral", ["filing_id"])
    op.create_index("ix_collateral_desc_tsv", "ucc_collateral", ["description_tsv"], postgresql_using="gin")

    # Filing History
    op.create_table(
        "ucc_filing_history",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("filing_id", sa.BigInteger, sa.ForeignKey("ucc_filings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_type", sa.String(50)),
        sa.Column("action_date", sa.Date),
        sa.Column("action_filing_number", sa.String(50)),
        sa.Column("description", sa.Text),
        sa.Column("raw_data", JSONB),
    )
    op.create_index("ix_history_filing", "ucc_filing_history", ["filing_id"])

    # Scrape Runs
    op.create_table(
        "scrape_runs",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("jurisdiction", sa.String(5), nullable=False),
        sa.Column("dataset", sa.String(50)),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(20), server_default="running"),
        sa.Column("records_fetched", sa.Integer, server_default="0"),
        sa.Column("records_created", sa.Integer, server_default="0"),
        sa.Column("records_updated", sa.Integer, server_default="0"),
        sa.Column("error_message", sa.Text),
        sa.Column("config", JSONB),
    )

    # Seed jurisdictions
    op.execute("""
        INSERT INTO jurisdictions (code, name, tier, scraper_status, data_source_type, portal_url, has_collateral, has_images, notes) VALUES
        ('CT', 'Connecticut', 1, 'active', 'socrata', 'https://data.ct.gov', false, false, 'Flat denormalized Socrata dataset (xfev-8smz). 831K records. No collateral descriptions.'),
        ('CO', 'Colorado', 1, 'active', 'socrata', 'https://data.colorado.gov', true, false, '4 normalized Socrata datasets joined on fileid. 2.5M+ filings. Includes collateral.'),
        ('OR', 'Oregon', 1, 'active', 'socrata', 'https://data.oregon.gov', false, true, 'Monthly flat dataset (snfi-f79b). ~5K records. Has image links.'),
        ('FL', 'Florida', 1, 'planned', 'sftp_bulk', 'https://dos.fl.gov/sunbiz', false, false, 'SFTP bulk download (federal liens). Commercial UCC via floridaucc.com TBD.'),
        ('NM', 'New Mexico', 2, 'planned', 'rest_api', 'https://enterprise.sos.nm.gov', false, true, 'REST API with Azure WAF. 4s rate limit.'),
        ('NY', 'New York', 2, 'planned', 'web_scrape', NULL, false, false, 'Web portal scrape needed'),
        ('TX', 'Texas', 2, 'planned', 'web_scrape', NULL, false, false, 'Web portal scrape needed'),
        ('IL', 'Illinois', 2, 'planned', 'web_scrape', NULL, false, false, 'Web portal scrape needed'),
        ('CA', 'California', 2, 'planned', 'web_scrape', NULL, false, false, 'Web portal scrape needed'),
        ('DE', 'Delaware', 2, 'planned', 'web_scrape', NULL, false, false, 'Web portal scrape needed')
    """)


def downgrade() -> None:
    op.drop_table("scrape_runs")
    op.drop_table("ucc_filing_history")
    op.drop_table("ucc_collateral")
    op.drop_table("ucc_secured_parties")
    op.drop_table("ucc_debtors")
    op.drop_table("ucc_filings")
    op.drop_table("jurisdictions")
