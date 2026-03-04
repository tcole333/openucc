"""Bulk upsert loader for scraped filings into PostgreSQL."""
import logging

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.db.models import Collateral, Debtor, Filing, FilingHistory, Jurisdiction, SecuredParty
from openucc.scrapers.types import ScrapedFiling

logger = logging.getLogger(__name__)


async def upsert_filing(session: AsyncSession, filing: ScrapedFiling) -> tuple[int, bool]:
    """Upsert a single filing and all its related entities.
    Returns (filing_id, was_created)."""

    # Check if filing already exists
    existing = await session.execute(
        select(Filing.id).where(
            Filing.jurisdiction == filing.jurisdiction,
            Filing.filing_number == filing.filing_number,
        )
    )
    existing_id = existing.scalar_one_or_none()

    if existing_id:
        # Update existing
        await session.execute(
            update(Filing)
            .where(Filing.id == existing_id)
            .values(
                filing_type=filing.filing_type,
                filing_type_detail=filing.filing_type_detail,
                filing_category=filing.filing_category,
                filing_date=filing.filing_date,
                lapse_date=filing.lapse_date,
                status=filing.status,
                original_filing_number=filing.original_filing_number,
                master_document_id=filing.master_document_id,
                image_url=filing.image_url,
                source_url=filing.source_url,
                raw_data=filing.raw_data,
                updated_at=func.now(),
            )
        )
        filing_id = existing_id
        was_created = False

        # Clear existing related entities
        for model in (Debtor, SecuredParty, Collateral, FilingHistory):
            await session.execute(model.__table__.delete().where(model.__table__.c.filing_id == filing_id))
    else:
        # Insert new
        result = await session.execute(
            Filing.__table__.insert()
            .values(
                jurisdiction=filing.jurisdiction,
                filing_number=filing.filing_number,
                filing_type=filing.filing_type,
                filing_type_detail=filing.filing_type_detail,
                filing_category=filing.filing_category,
                filing_date=filing.filing_date,
                lapse_date=filing.lapse_date,
                status=filing.status,
                original_filing_number=filing.original_filing_number,
                master_document_id=filing.master_document_id,
                image_url=filing.image_url,
                source_url=filing.source_url,
                raw_data=filing.raw_data,
            )
            .returning(Filing.__table__.c.id)
        )
        filing_id = result.scalar_one()
        was_created = True

    # Insert debtors
    for d in filing.debtors:
        await session.execute(
            Debtor.__table__.insert().values(
                filing_id=filing_id,
                name=d.name,
                name_type=d.name_type,
                first_name=d.first_name,
                middle_name=d.middle_name,
                last_name=d.last_name,
                suffix=d.suffix,
                organization_name=d.organization_name,
                address_line1=d.address.line1,
                address_line2=d.address.line2,
                city=d.address.city,
                state=d.address.state,
                zip=d.address.zip,
                country=d.address.country,
                record_status=d.record_status,
                source_id=d.source_id,
            )
        )

    # Insert secured parties
    for sp in filing.secured_parties:
        await session.execute(
            SecuredParty.__table__.insert().values(
                filing_id=filing_id,
                name=sp.name,
                name_type=sp.name_type,
                first_name=sp.first_name,
                middle_name=sp.middle_name,
                last_name=sp.last_name,
                suffix=sp.suffix,
                organization_name=sp.organization_name,
                address_line1=sp.address.line1,
                address_line2=sp.address.line2,
                city=sp.address.city,
                state=sp.address.state,
                zip=sp.address.zip,
                country=sp.address.country,
                record_status=sp.record_status,
                source_id=sp.source_id,
                is_assignor=sp.is_assignor,
            )
        )

    # Insert collateral
    for c in filing.collateral:
        await session.execute(
            Collateral.__table__.insert().values(
                filing_id=filing_id,
                description=c.description,
                additional_description=c.additional_description,
                is_farm_product=c.is_farm_product,
                farm_product_all_years=c.farm_product_all_years,
            )
        )

    # Insert history
    for h in filing.history:
        await session.execute(
            FilingHistory.__table__.insert().values(
                filing_id=filing_id,
                action_type=h.action_type,
                action_date=h.action_date,
                action_filing_number=h.action_filing_number,
                description=h.description,
                raw_data=h.raw_data,
            )
        )

    return filing_id, was_created


async def update_jurisdiction_stats(session: AsyncSession, jurisdiction: str) -> None:
    """Update total_filings count and last_successful_scrape for a jurisdiction."""
    result = await session.execute(
        select(func.count()).select_from(Filing).where(Filing.jurisdiction == jurisdiction)
    )
    count = result.scalar_one()

    await session.execute(
        update(Jurisdiction)
        .where(Jurisdiction.code == jurisdiction)
        .values(total_filings=count, last_successful_scrape=func.now())
    )
