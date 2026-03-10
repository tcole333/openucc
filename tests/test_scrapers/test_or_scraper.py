"""Tests for Oregon scraper party_type splitting logic."""
from unittest.mock import patch

import pytest

from openucc.scrapers.or_.scraper import OregonScraper


def _make_row(file_number, party_type, entity, entity_type="ORG", **kwargs):
    return {
        "file_number": file_number,
        "original_file_number": kwargs.get("original", ""),
        "filing_date": kwargs.get("filing_date", "2024-01-10"),
        "lapse_date": kwargs.get("lapse_date", "2029-01-10"),
        "lien_type": kwargs.get("lien_type", "UCC"),
        "file_type": kwargs.get("file_type", ""),
        "party_type": party_type,
        "entity_type": entity_type,
        "entity": entity,
        "mail_addr_1": kwargs.get("addr", "100 Oak St"),
        "mail_addr_2": "",
        "city_descr": kwargs.get("city", "Portland"),
        "st_cd_txt": kwargs.get("state", "OR"),
        "zip_code_txt": kwargs.get("zip", "97201"),
        "cntry_cd_txt": kwargs.get("country", "US"),
        "image_link": kwargs.get("image", ""),
    }


@pytest.mark.asyncio
async def test_or_splits_debtor_and_secured():
    scraper = OregonScraper()

    rows = [
        _make_row("12345", "DB", "PORTLAND BREWING CO"),
        _make_row("12345", "SP", "OREGON CREDIT UNION"),
    ]

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 1
    f = filings[0]
    assert f.filing_number == "12345"
    assert len(f.debtors) == 1
    assert f.debtors[0].name == "PORTLAND BREWING CO"
    assert len(f.secured_parties) == 1
    assert f.secured_parties[0].name == "OREGON CREDIT UNION"


@pytest.mark.asyncio
async def test_or_amendment_suffix_parsing():
    """Filing number with suffix (e.g. '62226-11') should derive original."""
    scraper = OregonScraper()

    rows = [_make_row("62226-11", "DB", "SOME DEBTOR")]

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert filings[0].filing_number == "62226-11"
    assert filings[0].original_filing_number == "62226"


@pytest.mark.asyncio
async def test_or_deduplicates_parties():
    """Same party name appearing in multiple rows should be deduped."""
    scraper = OregonScraper()

    rows = [
        _make_row("12345", "DB", "DUPLICATE CORP"),
        _make_row("12345", "DB", "DUPLICATE CORP"),  # dupe
        _make_row("12345", "SP", "LENDER LLC"),
    ]

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings[0].debtors) == 1
    assert len(filings[0].secured_parties) == 1


@pytest.mark.asyncio
async def test_or_individual_entity_type():
    scraper = OregonScraper()

    rows = [_make_row("12345", "DB", "Jane Doe", entity_type="IND")]

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filings = [f async for f in scraper.fetch_all()]

    assert filings[0].debtors[0].name_type == "individual"
    assert filings[0].debtors[0].organization_name is None


@pytest.mark.asyncio
async def test_or_raw_data_is_sectioned():
    scraper = OregonScraper()

    rows = [
        _make_row("12345", "DB", "PORTLAND BREWING CO"),
        _make_row("12345", "SP", "OREGON CREDIT UNION"),
    ]

    async def mock_paginate(dataset_id, where=None, order_by=":id"):
        for row in rows:
            yield row

    with patch.object(scraper, "_paginate", mock_paginate):
        filing = [f async for f in scraper.fetch_all()][0]

    assert set(filing.raw_data) == {"filing", "debtors", "secured_parties", "collateral", "history"}
    assert len(filing.raw_data["debtors"]) == 1
    assert len(filing.raw_data["secured_parties"]) == 1
