"""Integration tests for the upsert loader against real PostgreSQL."""
from datetime import date

import pytest
from sqlalchemy import select

from openucc.db.models import Collateral, Debtor, Filing, SecuredParty
from openucc.ingest.loader import upsert_filing
from openucc.scrapers.types import (
    ScrapedCollateral,
    ScrapedFiling,
    ScrapedParty,
)


def _make_filing(**kwargs) -> ScrapedFiling:
    defaults = {
        "jurisdiction": "CT",
        "filing_number": "TEST001",
        "filing_type": "initial",
        "filing_category": "ucc",
        "filing_date": date(2024, 1, 15),
        "lapse_date": date(2029, 1, 15),
        "status": "active",
    }
    defaults.update(kwargs)
    return ScrapedFiling(**defaults)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_upsert_creates_filing(session):
    filing = _make_filing(
        debtors=[ScrapedParty(name="ACME CORP", name_type="organization", organization_name="ACME CORP")],
        secured_parties=[ScrapedParty(name="BIG BANK", name_type="organization", organization_name="BIG BANK")],
    )

    filing_id, was_created = await upsert_filing(session, filing)
    await session.flush()

    assert was_created is True
    assert filing_id > 0

    result = await session.execute(select(Filing).where(Filing.id == filing_id))
    db_filing = result.scalar_one()
    assert db_filing.jurisdiction == "CT"
    assert db_filing.filing_number == "TEST001"

    debtors = await session.execute(select(Debtor).where(Debtor.filing_id == filing_id))
    assert len(debtors.scalars().all()) == 1

    sps = await session.execute(select(SecuredParty).where(SecuredParty.filing_id == filing_id))
    assert len(sps.scalars().all()) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_upsert_updates_existing(session):
    filing_v1 = _make_filing(filing_number="TEST_UPD_001", status="active")
    filing_id, created = await upsert_filing(session, filing_v1)
    await session.flush()
    assert created is True

    filing_v2 = _make_filing(filing_number="TEST_UPD_001", status="terminated")
    filing_id_2, created_2 = await upsert_filing(session, filing_v2)
    await session.flush()

    assert filing_id_2 == filing_id
    assert created_2 is False

    result = await session.execute(select(Filing).where(Filing.id == filing_id))
    db_filing = result.scalar_one()
    assert db_filing.status == "terminated"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_upsert_with_collateral(session):
    filing = _make_filing(
        filing_number="TEST_COL_001",
        collateral=[
            ScrapedCollateral(
                description="All inventory, equipment, and accounts receivable",
                is_farm_product=True,
            )
        ],
    )

    filing_id, _ = await upsert_filing(session, filing)
    await session.flush()

    result = await session.execute(select(Collateral).where(Collateral.filing_id == filing_id))
    cols = result.scalars().all()
    assert len(cols) == 1
    assert "inventory" in cols[0].description
    assert cols[0].is_farm_product is True
