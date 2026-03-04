"""Tests for New Mexico UCC scraper API parsing and field mapping."""
import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.nm.scraper import (
    NewMexicoScraper,
    _parse_date_nm,
    _parse_detail_parties,
    _parse_history,
    _parse_search_party,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "nm"


@pytest.fixture
def search_data():
    return json.loads((FIXTURES / "sample_search.json").read_text())


@pytest.fixture
def detail_data():
    return json.loads((FIXTURES / "sample_detail.json").read_text())


@pytest.fixture
def history_data():
    return json.loads((FIXTURES / "sample_history.json").read_text())


@pytest.mark.asyncio
async def test_nm_parses_search_results(search_data, detail_data, history_data):
    """Search results should be parsed into ScrapedFiling with correct fields."""
    scraper = NewMexicoScraper()

    call_count = 0

    async def mock_request(url):
        nonlocal call_count
        call_count += 1
        if "uccEntitySearch" in url:
            return search_data
        if "FilingDetail" in url:
            return detail_data
        if "History" in url:
            return history_data
        return None

    with patch.object(scraper, "_request", side_effect=mock_request):
        with patch.object(scraper, "close", new_callable=AsyncMock):
            filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 2

    f1 = next(f for f in filings if f.filing_number == "010417005")
    assert f1.jurisdiction == "NM"
    assert f1.filing_category == "ucc"
    assert f1.status == "active"
    assert f1.filing_date == date(2023, 3, 15)
    assert f1.lapse_date == date(2028, 3, 15)

    f2 = next(f for f in filings if f.filing_number == "020518006")
    assert f2.status == "terminated"
    assert f2.filing_date == date(2023, 5, 20)
    assert f2.lapse_date is None


@pytest.mark.asyncio
async def test_nm_detail_extraction(detail_data):
    """Detail endpoint should yield debtor and secured party with addresses."""
    debtors, secured = _parse_detail_parties(detail_data)

    assert len(debtors) == 1
    assert debtors[0].name == "ACME CORPORATION"
    assert debtors[0].name_type == "organization"
    assert debtors[0].address.line1 == "123 CENTRAL AVE"
    assert debtors[0].address.line2 == "SUITE 400"
    assert debtors[0].address.city == "ALBUQUERQUE"
    assert debtors[0].address.state == "NM"
    assert debtors[0].address.zip == "87102"

    assert len(secured) == 1
    assert secured[0].name == "FIRST NATIONAL BANK"
    assert secured[0].address.city == "SANTA FE"
    assert secured[0].address.state == "NM"
    assert secured[0].address.zip == "87501"


@pytest.mark.asyncio
async def test_nm_history_to_filing_history(history_data):
    """Amendments from history endpoint should become ScrapedHistoryEntry objects."""
    entries = _parse_history(history_data)

    assert len(entries) == 2

    assert entries[0].action_type == "Lien Amendment - Continuation"
    assert entries[0].action_date == date(2025, 1, 10)
    assert entries[0].action_filing_number == "20251234567B"
    assert entries[0].description == "https://enterprise.sos.nm.gov/api/report/GetImageByNum/abc123"

    assert entries[1].action_type == "Lien Amendment - Termination"
    assert entries[1].action_date == date(2026, 2, 15)
    assert entries[1].action_filing_number == "20261234567C"


@pytest.mark.asyncio
async def test_nm_deduplicates_across_searches(search_data, detail_data, history_data):
    """Same filing appearing in multiple prefix searches should not be duplicated."""
    scraper = NewMexicoScraper()

    # Both A* and B* searches return the same rows
    async def mock_request(url):
        if "uccEntitySearch" in url:
            return search_data  # Same 2 results every time
        if "FilingDetail" in url:
            return detail_data
        if "History" in url:
            return history_data
        return None

    with patch.object(scraper, "_request", side_effect=mock_request):
        with patch.object(scraper, "close", new_callable=AsyncMock):
            filings = [f async for f in scraper.fetch_all()]

    # Even though 36 prefixes * 2 rows = 72 raw results,
    # dedup by record_num should yield only 2 unique filings
    assert len(filings) == 2
    record_nums = {f.filing_number for f in filings}
    assert record_nums == {"010417005", "020518006"}


def test_nm_parse_date_formats():
    """NM date parser should handle MM/DD/YYYY, ISO, and edge cases."""
    assert _parse_date_nm("3/15/2023") == date(2023, 3, 15)
    assert _parse_date_nm("01/10/2025") == date(2025, 1, 10)
    assert _parse_date_nm("12/31/2024") == date(2024, 12, 31)
    assert _parse_date_nm("2023-03-15") == date(2023, 3, 15)
    assert _parse_date_nm("2023-03-15T10:30:00") == date(2023, 3, 15)
    assert _parse_date_nm("") is None
    assert _parse_date_nm(None) is None
    assert _parse_date_nm("  ") is None


def test_nm_parse_search_party():
    """Search row party format 'NAME - CITY, ST' should be parsed correctly."""
    party = _parse_search_party("ACME CORPORATION - ALBUQUERQUE, NM")
    assert party is not None
    assert party.name == "ACME CORPORATION"
    assert party.address.city == "ALBUQUERQUE"
    assert party.address.state == "NM"

    # Party with no location
    party2 = _parse_search_party("BETA LLC")
    assert party2 is not None
    assert party2.name == "BETA LLC"

    # Empty string
    assert _parse_search_party("") is None
    assert _parse_search_party(None) is None
