"""Tests for New Mexico UCC scraper API parsing and field mapping."""
import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.nm.scraper import (
    NewMexicoScraper,
    _infer_name_type,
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

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 2

    f1 = next(f for f in filings if f.filing_number == "20190083758F")
    assert f1.jurisdiction == "NM"
    assert f1.filing_category == "ucc"
    assert f1.status == "lapsed"
    assert f1.filing_date == date(2019, 10, 23)
    assert f1.lapse_date == date(2024, 10, 23)

    f2 = next(f for f in filings if f.filing_number == "20180060225C")
    assert f2.status == "terminated"
    assert f2.filing_date == date(2022, 12, 21)
    assert f2.lapse_date == date(2028, 1, 6)


@pytest.mark.asyncio
async def test_nm_detail_extraction(detail_data):
    """Detail endpoint should yield debtor and secured party with addresses."""
    debtors, secured = _parse_detail_parties(detail_data)

    assert len(debtors) == 1
    assert debtors[0].name == "Philip J Montoya, Trustee for the Bankruptcy Estate of Johnny Lee Chavez"
    assert debtors[0].name_type == "organization"
    assert debtors[0].address.line1 == "PO Box 608"
    assert debtors[0].address.city == "Albuquerque"
    assert debtors[0].address.state == "NM"
    assert debtors[0].address.zip == "87103"

    assert len(secured) == 1
    assert secured[0].name == "Zia Trust, Inc., as Custodian for Richard Thom"
    assert secured[0].address.line1 == "PO Box 30928"
    assert secured[0].address.city == "Albuquerque"
    assert secured[0].address.state == "NM"
    assert secured[0].address.zip == "87190"


@pytest.mark.asyncio
async def test_nm_history_to_filing_history(history_data):
    """Amendments from history endpoint should become ScrapedHistoryEntry objects."""
    entries = _parse_history(history_data)

    assert len(entries) == 1

    assert entries[0].action_type == "Lien Financing Statement"
    assert entries[0].action_date == date(2019, 10, 23)
    assert entries[0].action_filing_number == "20190083758F"
    assert "GetImageByNum" in entries[0].description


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

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        filings = [f async for f in scraper.fetch_all()]

    # Even though 36 prefixes * 2 rows = 72 raw results,
    # dedup by record_num should yield only 2 unique filings
    assert len(filings) == 2
    record_nums = {f.filing_number for f in filings}
    assert record_nums == {"20190083758F", "20180060225C"}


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
    assert party.name_type == "organization"
    assert party.address.city == "ALBUQUERQUE"
    assert party.address.state == "NM"

    party_individual = _parse_search_party("HOY, LONNIE R  - MAXWELL, NM")
    assert party_individual is not None
    assert party_individual.name_type == "individual"

    # Party with no location
    party2 = _parse_search_party("BETA LLC")
    assert party2 is not None
    assert party2.name == "BETA LLC"

    # Empty string
    assert _parse_search_party("") is None
    assert _parse_search_party(None) is None


def test_nm_infer_name_type_uses_simple_truthful_heuristics():
    assert _infer_name_type("HOY, LONNIE R") == "individual"
    assert _infer_name_type("BANK OF AMERICA, N.A.") == "organization"
    assert (
        _infer_name_type(
            "Philip J Montoya, Trustee for the Bankruptcy Estate of Johnny Lee Chavez"
        )
        == "organization"
    )


@pytest.mark.asyncio
async def test_nm_individual_search_builds_name_type_1_query():
    scraper = NewMexicoScraper()
    captured_url = None

    async def mock_request(url):
        nonlocal captured_url
        captured_url = url
        return {"rows": {}}

    with patch.object(scraper, "_request", side_effect=mock_request):
        await scraper._search_individual("JO", "SMITH")

    assert captured_url is not None
    assert "NameTypeId=1" in captured_url
    assert "firstName=JO" in captured_url
    assert "lastName=SMITH" in captured_url


@pytest.mark.asyncio
async def test_nm_iter_search_rows_recurses_when_prefix_hits_cap(search_data):
    scraper = NewMexicoScraper()

    def _row(record_num, debtor):
        return {
            "TITLE": [record_num, ""],
            "ID": 1,
            "DEBTOR": debtor,
            "RECORD_NUM": record_num,
            "RECORD_TYPE": "Lien Financing Statement",
            "SEC_PARTY": "BANK - ALBUQUERQUE, NM",
            "STATUS": "Active",
            "FILING_DATE": "10/23/2019 3:20 PM",
            "LAPSE_DATE": "10/23/2024 12:00 AM",
            "PAGE_COUNT": 1,
        }

    capped_rows = {str(i): _row(f"TOP{i}", "ACME LLC - ALBUQUERQUE, NM") for i in range(100)}
    responses = {
        "S": {"rows": capped_rows},
        "SA": {"rows": {"1": _row("SA001", "SMITH, JOHN T  - RATON, NM")}},
    }

    async def mock_search(prefix):
        return responses.get(prefix, {"rows": {}})

    with patch.object(scraper, "_search", side_effect=mock_search):
        rows = [row async for row in scraper._iter_search_rows("S")]

    assert len(rows) == 1
    assert rows[0]["RECORD_NUM"] == "SA001"


@pytest.mark.asyncio
async def test_nm_fetch_all_respects_max_filings(search_data, detail_data, history_data):
    scraper = NewMexicoScraper(max_filings=1)

    async def mock_search(prefix):
        if prefix == "A":
            return search_data
        return {"rows": {}}

    async def mock_request(url):
        if "FilingDetail" in url:
            return detail_data
        if "History" in url:
            return history_data
        return None

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_request", side_effect=mock_request),
        patch.object(scraper, "close", new_callable=AsyncMock),
    ):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 1
