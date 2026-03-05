"""Tests for California UCC scraper API parsing and field mapping."""

import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.ca.scraper import (
    ENDPOINT_SERVER_STATUS,
    CaliforniaScraper,
    _normalize_filing_type,
    _parse_date_ca,
    _parse_detail,
    _parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ca"


@pytest.fixture
def search_data():
    return json.loads((FIXTURES / "search_response.json").read_text())


@pytest.fixture
def detail_data():
    return json.loads((FIXTURES / "detail_response.json").read_text())


def test_parse_date_ca_iso():
    """ISO dates from REST API should parse correctly."""
    assert _parse_date_ca("2023-05-15") == date(2023, 5, 15)
    assert _parse_date_ca("2024-01-01") == date(2024, 1, 1)
    assert _parse_date_ca("2028-12-31") == date(2028, 12, 31)


def test_parse_date_ca_iso_with_time():
    """ISO dates with time component should strip time."""
    assert _parse_date_ca("2023-05-15T10:30:00") == date(2023, 5, 15)
    assert _parse_date_ca("2024-01-20T00:00:00Z") == date(2024, 1, 20)


def test_parse_date_ca_mm_dd_yyyy():
    """MM/DD/YYYY fallback should work."""
    assert _parse_date_ca("05/15/2023") == date(2023, 5, 15)
    assert _parse_date_ca("1/1/2024") == date(2024, 1, 1)


def test_parse_date_ca_edge_cases():
    """Empty, None, and whitespace should return None."""
    assert _parse_date_ca("") is None
    assert _parse_date_ca(None) is None
    assert _parse_date_ca("  ") is None
    assert _parse_date_ca("not-a-date") is None


def test_parse_search_results(search_data):
    """Search response should yield filing stubs with FilingNumber."""
    results = _parse_search_results(search_data)
    assert len(results) == 3
    assert results[0]["FilingNumber"] == "2023-0501234"
    assert results[1]["FilingNumber"] == "2024-0102345"
    assert results[2]["FilingNumber"] == "2022-0789012"


def test_parse_search_results_empty():
    """Empty Results array should return empty list."""
    assert _parse_search_results({"Results": []}) == []
    assert _parse_search_results({}) == []
    assert _parse_search_results({"Results": "not-a-list"}) == []


def test_parse_detail(detail_data):
    """Detail response should parse into complete ScrapedFiling."""
    filing = _parse_detail(detail_data)

    assert filing is not None
    assert filing.jurisdiction == "CA"
    assert filing.filing_number == "2023-0501234"
    assert filing.filing_type == "initial"
    assert filing.filing_type_detail == "UCC-1"
    assert filing.filing_category == "ucc"
    assert filing.filing_date == date(2023, 5, 15)
    assert filing.lapse_date == date(2028, 5, 15)
    assert filing.status == "active"

    assert len(filing.debtors) == 1
    assert filing.debtors[0].name == "PACIFIC COAST ENTERPRISES LLC"
    assert filing.debtors[0].name_type == "organization"
    assert filing.debtors[0].address.line1 == "1200 MARKET ST"
    assert filing.debtors[0].address.city == "SAN FRANCISCO"
    assert filing.debtors[0].address.state == "CA"
    assert filing.debtors[0].address.zip == "94103"

    assert len(filing.secured_parties) == 1
    assert filing.secured_parties[0].name == "BANK OF THE WEST"
    assert filing.secured_parties[0].address.city == "SAN FRANCISCO"


def test_parse_detail_no_filing_number():
    """Detail without FilingNumber should return None."""
    assert _parse_detail({}) is None
    assert _parse_detail({"Status": "Active"}) is None


def test_normalize_filing_type():
    """Filing type normalization should cover common CA types."""
    assert _normalize_filing_type("UCC-1") == "initial"
    assert _normalize_filing_type("ucc-1") == "initial"
    assert _normalize_filing_type("UCC1") == "initial"
    assert _normalize_filing_type("UCC-3") == "amendment"
    assert _normalize_filing_type("Amendment") == "amendment"
    assert _normalize_filing_type("Continuation") == "continuation"
    assert _normalize_filing_type("Termination") == "termination"
    assert _normalize_filing_type("Assignment") == "assignment"
    assert _normalize_filing_type("Correction") == "correction"
    assert _normalize_filing_type("Unknown Type") == "unknown type"


@pytest.mark.asyncio
async def test_ca_fetch_all_parses_and_deduplicates(search_data, detail_data):
    """fetch_all should yield deduplicated ScrapedFiling objects from prefix search."""
    scraper = CaliforniaScraper()

    def _make_detail(filing_number: str) -> dict:
        """Build a detail response for a given filing number."""
        d = dict(detail_data)
        d["FilingNumber"] = filing_number
        return d

    async def mock_request(url):
        if "UCCDebtorSearch" in url:
            return search_data
        if "UCCFilingDetail" in url:
            # Extract filing number from query param
            for stub in search_data["Results"]:
                if stub["FilingNumber"] in url:
                    return _make_detail(stub["FilingNumber"])
            return detail_data
        return None

    with (
        patch.object(scraper, "_request", side_effect=mock_request),
        patch.object(scraper, "close", new_callable=AsyncMock),
        patch.object(scraper, "_get_api_key", return_value="test-key"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # 3 unique filing numbers from search, but dedup across 36 prefixes
    assert len(filings) == 3
    filing_numbers = {f.filing_number for f in filings}
    assert "2023-0501234" in filing_numbers
    assert "2024-0102345" in filing_numbers
    assert "2022-0789012" in filing_numbers


@pytest.mark.asyncio
async def test_ca_fetch_all_no_api_key():
    """fetch_all should return immediately with no API key."""
    scraper = CaliforniaScraper()

    with patch.object(scraper, "_get_api_key", return_value=None):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 0


@pytest.mark.asyncio
async def test_ca_health_check_uses_server_status():
    """health_check should use the ServerStatus endpoint."""
    scraper = CaliforniaScraper()
    requested_urls = []

    async def mock_request(url):
        requested_urls.append(url)
        return {"status": "ok"}

    with (
        patch.object(scraper, "_request", side_effect=mock_request),
        patch.object(scraper, "close", new_callable=AsyncMock),
    ):
        result = await scraper.health_check()

    assert result is True
    assert len(requested_urls) == 1
    assert ENDPOINT_SERVER_STATUS in requested_urls[0]
