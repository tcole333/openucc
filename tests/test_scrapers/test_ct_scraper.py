"""Tests for Connecticut scraper field mapping and grouping logic."""
import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.ct.scraper import ConnecticutScraper


@pytest.fixture
def ct_sample_rows():
    fixture_path = Path(__file__).parent.parent / "fixtures" / "ct" / "sample_rows.json"
    return json.loads(fixture_path.read_text())


@pytest.mark.asyncio
async def test_ct_groups_by_filing_number(ct_sample_rows):
    """CT rows with same filing number should be grouped into one filing."""
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    # 3 rows but only 2 unique filing numbers
    assert len(filings) == 2


@pytest.mark.asyncio
async def test_ct_debtor_merging(ct_sample_rows):
    """Filing 0005229652 has 2 rows with different debtors — both should be attached."""
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = {f.filing_number: f async for f in scraper.fetch_all()}

    acme = filings["0005229652"]
    assert len(acme.debtors) == 2
    assert {d.name for d in acme.debtors} == {"ACME CORPORATION", "ACME SUBSIDIARY LLC"}
    # Same secured party appears in both rows, should be deduped
    assert len(acme.secured_parties) == 1
    assert acme.secured_parties[0].name == "FIRST NATIONAL BANK"


@pytest.mark.asyncio
async def test_ct_individual_debtor_name_assembly(ct_sample_rows):
    """Individual debtor names should be assembled from first/middle/last fields."""
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = {f.filing_number: f async for f in scraper.fetch_all()}

    smith_filing = filings["0005229653"]
    assert len(smith_filing.debtors) == 1
    debtor = smith_filing.debtors[0]
    assert debtor.name == "John A Smith"
    assert debtor.name_type == "individual"
    assert debtor.first_name == "John"
    assert debtor.last_name == "Smith"


@pytest.mark.asyncio
async def test_ct_9999_lapse_date_normalized(ct_sample_rows):
    """9999-12-31 lapse dates should be normalized to None."""
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = {f.filing_number: f async for f in scraper.fetch_all()}

    assert filings["0005229652"].lapse_date == date(2025, 1, 15)
    assert filings["0005229653"].lapse_date is None


@pytest.mark.asyncio
async def test_ct_filing_type_mapping(ct_sample_rows):
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    for f in filings:
        assert f.filing_type == "initial"
        assert f.jurisdiction == "CT"


@pytest.mark.asyncio
async def test_ct_category_mapping(ct_sample_rows):
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = {f.filing_number: f async for f in scraper.fetch_all()}

    assert filings["0005229652"].filing_category == "ucc"
    assert filings["0005229653"].filing_category == "irs_lien"


@pytest.mark.asyncio
async def test_ct_raw_data_is_sectioned(ct_sample_rows):
    scraper = ConnecticutScraper()

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in ct_sample_rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = {f.filing_number: f async for f in scraper.fetch_all()}

    filing = filings["0005229652"]
    assert set(filing.raw_data) == {"filing", "debtors", "secured_parties", "collateral", "history"}
    assert len(filing.raw_data["debtors"]) == 2
    assert len(filing.raw_data["secured_parties"]) == 1
