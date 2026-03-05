"""Bulk upsert loader for scraped filings into PostgreSQL."""
import logging

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from openucc.db.models import Collateral, Debtor, Filing, FilingHistory, Jurisdiction, SecuredParty
from openucc.scrapers.types import ScrapedFiling
from openucc.utils.name_normalize import normalize_name

logger = logging.getLogger(__name__)


async def batch_upsert_filings(
    session: AsyncSession, filings: list[ScrapedFiling]
) -> list[tuple[int, bool]]:
    """Batch upsert filings and all related entities.

    Uses INSERT ON CONFLICT DO UPDATE for filings, bulk DELETE + INSERT for children.
    Returns list of (filing_id, was_created) tuples matching input order.
    """
    if not filings:
        return []

    filing_table = Filing.__table__

    # 1. Pre-fetch existing filing IDs for the batch
    keys = [(f.jurisdiction, f.filing_number) for f in filings]
    existing_result = await session.execute(
        select(Filing.id, Filing.jurisdiction, Filing.filing_number).where(
            tuple_(Filing.jurisdiction, Filing.filing_number).in_(keys)
        )
    )
    existing_map = {
        (row.jurisdiction, row.filing_number): row.id for row in existing_result
    }

    # 2. Batch INSERT ON CONFLICT DO UPDATE all filings, RETURNING ids
    filing_values = [
        {
            "jurisdiction": f.jurisdiction,
            "filing_number": f.filing_number,
            "filing_type": f.filing_type,
            "filing_type_detail": f.filing_type_detail,
            "filing_category": f.filing_category,
            "filing_date": f.filing_date,
            "lapse_date": f.lapse_date,
            "status": f.status,
            "original_filing_number": f.original_filing_number,
            "master_document_id": f.master_document_id,
            "image_url": f.image_url,
            "source_url": f.source_url,
            "raw_data": f.raw_data,
        }
        for f in filings
    ]

    stmt = pg_insert(filing_table).values(filing_values)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_filing_jurisdiction_number",
        set_={
            "filing_type": stmt.excluded.filing_type,
            "filing_type_detail": stmt.excluded.filing_type_detail,
            "filing_category": stmt.excluded.filing_category,
            "filing_date": stmt.excluded.filing_date,
            "lapse_date": stmt.excluded.lapse_date,
            "status": stmt.excluded.status,
            "original_filing_number": stmt.excluded.original_filing_number,
            "master_document_id": stmt.excluded.master_document_id,
            "image_url": stmt.excluded.image_url,
            "source_url": stmt.excluded.source_url,
            "raw_data": stmt.excluded.raw_data,
            "updated_at": func.now(),
        },
    ).returning(filing_table.c.id, filing_table.c.jurisdiction, filing_table.c.filing_number)

    result = await session.execute(stmt)
    id_map = {
        (row.jurisdiction, row.filing_number): row.id for row in result
    }

    # Build results list and identify updated filing IDs
    results = []
    updated_ids = []
    for f in filings:
        key = (f.jurisdiction, f.filing_number)
        fid = id_map[key]
        was_created = key not in existing_map
        results.append((fid, was_created))
        if not was_created:
            updated_ids.append(fid)

    # 3. Batch DELETE children of updated filings
    if updated_ids:
        for model in (Debtor, SecuredParty, Collateral, FilingHistory):
            await session.execute(
                model.__table__.delete().where(model.__table__.c.filing_id.in_(updated_ids))
            )

    # 4. Batch INSERT all children
    debtor_rows = []
    sp_rows = []
    collateral_rows = []
    history_rows = []

    for f in filings:
        fid = id_map[(f.jurisdiction, f.filing_number)]

        for d in f.debtors:
            debtor_rows.append({
                "filing_id": fid,
                "name": d.name,
                "name_type": d.name_type,
                "name_normalized": normalize_name(d.name, d.name_type),
                "first_name": d.first_name,
                "middle_name": d.middle_name,
                "last_name": d.last_name,
                "suffix": d.suffix,
                "organization_name": d.organization_name,
                "address_line1": d.address.line1,
                "address_line2": d.address.line2,
                "city": d.address.city,
                "state": d.address.state,
                "zip": d.address.zip,
                "country": d.address.country,
                "record_status": d.record_status,
                "source_id": d.source_id,
            })

        for sp in f.secured_parties:
            sp_rows.append({
                "filing_id": fid,
                "name": sp.name,
                "name_type": sp.name_type,
                "name_normalized": normalize_name(sp.name, sp.name_type),
                "first_name": sp.first_name,
                "middle_name": sp.middle_name,
                "last_name": sp.last_name,
                "suffix": sp.suffix,
                "organization_name": sp.organization_name,
                "address_line1": sp.address.line1,
                "address_line2": sp.address.line2,
                "city": sp.address.city,
                "state": sp.address.state,
                "zip": sp.address.zip,
                "country": sp.address.country,
                "record_status": sp.record_status,
                "source_id": sp.source_id,
                "is_assignor": sp.is_assignor,
            })

        for c in f.collateral:
            collateral_rows.append({
                "filing_id": fid,
                "description": c.description,
                "additional_description": c.additional_description,
                "is_farm_product": c.is_farm_product,
                "farm_product_all_years": c.farm_product_all_years,
            })

        for h in f.history:
            history_rows.append({
                "filing_id": fid,
                "action_type": h.action_type,
                "action_date": h.action_date,
                "action_filing_number": h.action_filing_number,
                "description": h.description,
                "raw_data": h.raw_data,
            })

    if debtor_rows:
        await session.execute(Debtor.__table__.insert(), debtor_rows)
    if sp_rows:
        await session.execute(SecuredParty.__table__.insert(), sp_rows)
    if collateral_rows:
        await session.execute(Collateral.__table__.insert(), collateral_rows)
    if history_rows:
        await session.execute(FilingHistory.__table__.insert(), history_rows)

    return results


async def upsert_filing(session: AsyncSession, filing: ScrapedFiling) -> tuple[int, bool]:
    """Upsert a single filing. Thin wrapper around batch_upsert_filings."""
    results = await batch_upsert_filings(session, [filing])
    return results[0]


async def update_jurisdiction_stats(
    session: AsyncSession,
    jurisdiction: str,
    stats: dict | None = None,
) -> None:
    """Update total_filings count and last_successful_scrape for a jurisdiction.

    If stats dict is provided (from pipeline), increments total_filings by records_created.
    Otherwise falls back to COUNT(*) for CLI reconciliation.
    """
    if stats and stats.get("records_created", 0) > 0:
        await session.execute(
            update(Jurisdiction)
            .where(Jurisdiction.code == jurisdiction)
            .values(
                total_filings=Jurisdiction.total_filings + stats["records_created"],
                last_successful_scrape=func.now(),
            )
        )
    else:
        result = await session.execute(
            select(func.count()).select_from(Filing).where(Filing.jurisdiction == jurisdiction)
        )
        count = result.scalar_one()

        await session.execute(
            update(Jurisdiction)
            .where(Jurisdiction.code == jurisdiction)
            .values(total_filings=count, last_successful_scrape=func.now())
        )
