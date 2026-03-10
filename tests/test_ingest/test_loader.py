"""Integration tests for the upsert loader against real PostgreSQL."""
from datetime import date

import pytest
from sqlalchemy import select

from openucc.db.models import Collateral, Debtor, Filing, SecuredParty
from openucc.ingest.loader import batch_upsert_filings, upsert_filing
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


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_upsert_creates_multiple(session):
    """10 filings in one batch call."""
    filings = [
        _make_filing(
            filing_number=f"BATCH_{i:03d}",
            debtors=[ScrapedParty(name=f"DEBTOR {i}", name_type="organization")],
        )
        for i in range(10)
    ]

    results = await batch_upsert_filings(session, filings)
    await session.flush()

    assert len(results) == 10
    assert all(was_created for _, was_created in results)

    ids = [fid for fid, _ in results]
    assert len(set(ids)) == 10  # all unique

    # Verify debtors were created
    for fid, _ in results:
        debtors = await session.execute(select(Debtor).where(Debtor.filing_id == fid))
        assert len(debtors.scalars().all()) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_upsert_mixed_create_update(session):
    """Existing + new filings in the same batch."""
    # Create one filing first
    existing = _make_filing(filing_number="MIXED_001", status="active")
    existing_id, _ = await upsert_filing(session, existing)
    await session.flush()

    # Batch with the existing filing (updated) + a new one
    batch = [
        _make_filing(filing_number="MIXED_001", status="terminated"),
        _make_filing(filing_number="MIXED_002", status="active"),
    ]
    results = await batch_upsert_filings(session, batch)
    await session.flush()

    assert len(results) == 2
    # First was updated (same ID, not created)
    assert results[0] == (existing_id, False)
    # Second was created
    assert results[1][1] is True

    # Verify update applied
    result = await session.execute(select(Filing).where(Filing.id == existing_id))
    assert result.scalar_one().status == "terminated"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_upsert_replaces_children_on_update(session):
    """Verifies child delete+reinsert on update."""
    # Create filing with 1 debtor
    original = _make_filing(
        filing_number="CHILD_REPLACE",
        debtors=[ScrapedParty(name="OLD DEBTOR", name_type="organization")],
    )
    filing_id, _ = await upsert_filing(session, original)
    await session.flush()

    # Update with 2 different debtors
    updated = _make_filing(
        filing_number="CHILD_REPLACE",
        debtors=[
            ScrapedParty(name="NEW DEBTOR A", name_type="organization"),
            ScrapedParty(name="NEW DEBTOR B", name_type="organization"),
        ],
    )
    results = await batch_upsert_filings(session, [updated])
    await session.flush()

    assert results[0] == (filing_id, False)

    # Should have 2 new debtors, not 3 (old one deleted)
    debtors = await session.execute(
        select(Debtor).where(Debtor.filing_id == filing_id).order_by(Debtor.name)
    )
    debtor_list = debtors.scalars().all()
    assert len(debtor_list) == 2
    assert debtor_list[0].name == "NEW DEBTOR A"
    assert debtor_list[1].name == "NEW DEBTOR B"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_upsert_persists_individual_party_fields(session):
    filing = _make_filing(
        filing_number="INDIVIDUAL_001",
        debtors=[
            ScrapedParty(
                name="Ellen E Jimenez",
                name_type="individual",
                first_name="Ellen",
                middle_name="E",
                last_name="Jimenez",
            )
        ],
        secured_parties=[
            ScrapedParty(
                name="Robert B Palmer",
                name_type="individual",
                first_name="Robert",
                middle_name="B",
                last_name="Palmer",
            )
        ],
    )

    filing_id, _ = await upsert_filing(session, filing)
    await session.flush()

    debtor = (
        await session.execute(select(Debtor).where(Debtor.filing_id == filing_id))
    ).scalar_one()
    secured = (
        await session.execute(select(SecuredParty).where(SecuredParty.filing_id == filing_id))
    ).scalar_one()

    assert debtor.first_name == "Ellen"
    assert debtor.middle_name == "E"
    assert debtor.last_name == "Jimenez"
    assert debtor.organization_name is None
    assert secured.first_name == "Robert"
    assert secured.last_name == "Palmer"
    assert secured.organization_name is None
