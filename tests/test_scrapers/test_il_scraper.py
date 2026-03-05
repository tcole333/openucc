"""Tests for Illinois UCC scraper HTML parsing and field mapping."""

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from openucc.scrapers.il.scraper import (
    FILING_TYPE_MAP,
    IllinoisScraper,
    _build_scraped_filings,
    _detect_recaptcha_block,
    _parse_address_il,
    _parse_date_il,
    parse_il_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "il"


@pytest.fixture
def search_html():
    return (FIXTURES / "search_results.html").read_text()


@pytest.fixture
def empty_html():
    return (FIXTURES / "no_results.html").read_text()


def test_parse_il_results(search_html):
    """Search results HTML should parse into filing dicts."""
    results = parse_il_results(search_html)

    assert len(results) == 3

    r1 = results[0]
    assert r1["filing_number"] == "2023IL0012345"
    assert r1["filing_date"] == "03/15/2023"
    assert r1["lapse_date"] == "03/15/2028"
    assert r1["filing_type"] == "Initial Financing Statement"
    assert r1["debtor_name"] == "MIDWEST SUPPLY CO"
    assert "CHICAGO" in r1["debtor_address"]
    assert r1["secured_party_name"] == "FIRST MIDWEST BANK"
    assert r1["status"] == "Active"

    r2 = results[1]
    assert r2["filing_number"] == "2024IL0056789"
    assert r2["debtor_name"] == "PRAIRIE LAND HOLDINGS LLC"

    r3 = results[2]
    assert r3["filing_number"] == "2022IL0098765"
    assert r3["filing_type"] == "Amendment"
    assert r3["status"] == "Terminated"


def test_parse_il_results_empty(empty_html):
    """No-results page should return empty list."""
    results = parse_il_results(empty_html)
    assert results == []


def test_parse_date_il():
    """IL date parser should handle MM/DD/YYYY and edge cases."""
    assert _parse_date_il("03/15/2023") == date(2023, 3, 15)
    assert _parse_date_il("06/20/2024") == date(2024, 6, 20)
    assert _parse_date_il("11/01/2022") == date(2022, 11, 1)
    assert _parse_date_il("12/31/9999") is None
    assert _parse_date_il("") is None
    assert _parse_date_il(None) is None
    assert _parse_date_il("  ") is None


def test_parse_address_il_full():
    """Address with street, city, state, zip should parse correctly."""
    addr = _parse_address_il("500 W MADISON ST, CHICAGO, IL 60661")
    assert addr.line1 == "500 W MADISON ST"
    assert addr.city == "CHICAGO"
    assert addr.state == "IL"
    assert addr.zip == "60661"


def test_parse_address_il_with_suite():
    """Address with suite should preserve it."""
    addr = _parse_address_il("200 S WACKER DR, SUITE 1500, CHICAGO, IL 60606")
    assert addr.line1 == "200 S WACKER DR"
    assert addr.line2 == "SUITE 1500"
    assert addr.city == "CHICAGO"
    assert addr.state == "IL"
    assert addr.zip == "60606"


def test_parse_address_il_empty():
    """Empty or None address should return empty ScrapedAddress."""
    addr = _parse_address_il("")
    assert addr.line1 is None
    assert addr.city is None

    addr2 = _parse_address_il(None)
    assert addr2.line1 is None


def test_build_scraped_filings(search_html):
    """Parsed results should convert to ScrapedFiling objects."""
    results = parse_il_results(search_html)
    filings = _build_scraped_filings(results)

    assert len(filings) == 3

    f1 = filings[0]
    assert f1.jurisdiction == "IL"
    assert f1.filing_number == "2023IL0012345"
    assert f1.filing_type == "initial"
    assert f1.filing_type_detail == "Initial Financing Statement"
    assert f1.filing_category == "ucc"
    assert f1.filing_date == date(2023, 3, 15)
    assert f1.lapse_date == date(2028, 3, 15)
    assert f1.status == "active"
    assert len(f1.debtors) == 1
    assert f1.debtors[0].name == "MIDWEST SUPPLY CO"
    assert f1.debtors[0].name_type == "organization"
    assert f1.debtors[0].address.city == "CHICAGO"
    assert f1.debtors[0].address.state == "IL"
    assert len(f1.secured_parties) == 1
    assert f1.secured_parties[0].name == "FIRST MIDWEST BANK"

    f3 = filings[2]
    assert f3.filing_type == "amendment"
    assert f3.status == "terminated"
    assert f3.lapse_date is None


def test_filing_type_map_coverage():
    """FILING_TYPE_MAP should cover all expected IL filing types."""
    assert FILING_TYPE_MAP["initial financing statement"] == "initial"
    assert FILING_TYPE_MAP["financing statement"] == "initial"
    assert FILING_TYPE_MAP["amendment"] == "amendment"
    assert FILING_TYPE_MAP["continuation"] == "continuation"
    assert FILING_TYPE_MAP["termination"] == "termination"
    assert FILING_TYPE_MAP["assignment"] == "assignment"
    assert FILING_TYPE_MAP["correction statement"] == "correction"


def test_detect_recaptcha_block():
    """reCAPTCHA detection should catch challenge pages."""
    assert _detect_recaptcha_block("<html>recaptcha-challenge detected</html>") is True
    assert _detect_recaptcha_block("<html>unusual traffic from your network</html>") is True
    assert _detect_recaptcha_block("<html>CAPTCHA required</html>") is True
    assert _detect_recaptcha_block("<html>Normal search results</html>") is False


@pytest.mark.asyncio
async def test_il_fetch_all_with_mocked_browser(search_html, empty_html):
    """fetch_all should yield deduplicated filings from browser search."""
    scraper = IllinoisScraper()

    mock_page = AsyncMock()
    mock_page.url = "https://apps.ilsos.gov/uccsearch/"

    async def mock_search(page, prefix, human_type_fn, human_delay_fn):
        if prefix == "A":
            return search_html
        return empty_html

    mock_context = AsyncMock()
    mock_context.__aenter__ = AsyncMock(return_value=mock_page)
    mock_context.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("openucc.scrapers.browser.stealth_browser", return_value=mock_context),
        patch("openucc.scrapers.browser.human_delay", new_callable=AsyncMock),
        patch("openucc.scrapers.browser.human_type", new_callable=AsyncMock),
        patch.object(scraper, "_search_debtor_org", side_effect=mock_search),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # 3 filings from "A" prefix
    assert len(filings) == 3
    filing_numbers = {f.filing_number for f in filings}
    assert "2023IL0012345" in filing_numbers
    assert "2024IL0056789" in filing_numbers
    assert "2022IL0098765" in filing_numbers
