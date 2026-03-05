"""Tests for Illinois UCC scraper HTML parsing and field mapping."""

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.il.scraper import (
    IllinoisScraper,
    _build_scraped_filings,
    _detect_recaptcha_block,
    _parse_date_il,
    _parse_name_address_cell,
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
    """Search results HTML should parse into filing dicts with 4-column structure."""
    results = parse_il_results(search_html)

    assert len(results) == 3

    r1 = results[0]
    assert r1["filing_number"] == "028613725"
    assert "06/22/2022" in r1["filing_date"]
    assert r1["debtor_name"] == "MIDWEST ASSOCIATES, LLC"
    assert r1["debtor_address"].line1 == "804 STEVENS CREEK CT"
    assert r1["debtor_address"].city == "FORSYTH"
    assert r1["debtor_address"].state == "IL"
    assert r1["debtor_address"].zip == "62535-0000"
    assert r1["secured_party_name"] == "DEERE & COMPANY"
    assert r1["secured_party_address"].city == "JOHNSTON"
    assert r1["secured_party_address"].state == "IA"

    r2 = results[1]
    assert r2["filing_number"] == "027771254"
    assert r2["debtor_name"] == "MIDWEST LIMITED PARTNERSHIP"
    assert r2["debtor_address"].city == "CHICAGO"
    assert r2["secured_party_name"] == "CITY OF CHICAGO, DEPT. OF PLANNING & DEVELOPMENT C/O DEPARTMENT"

    r3 = results[2]
    assert r3["filing_number"] == "005419506"
    assert r3["debtor_name"] == "MIDWEST BANK"
    assert r3["secured_party_name"] == "FEDERAL HOME LOAN BANK OF CHICAGO"


def test_parse_il_results_empty(empty_html):
    """No-results page should return empty list."""
    results = parse_il_results(empty_html)
    assert results == []


def test_parse_date_il():
    """IL date parser should handle MM/DD/YYYY and multiline date/time."""
    assert _parse_date_il("06/22/2022") == date(2022, 6, 22)
    assert _parse_date_il("10/13/2021") == date(2021, 10, 13)
    assert _parse_date_il("06/17/2002") == date(2002, 6, 17)
    # Multiline: date + time (as seen in real portal cells)
    assert _parse_date_il("06/22/2022\n05:00") == date(2022, 6, 22)
    assert _parse_date_il("12/31/9999") is None
    assert _parse_date_il("") is None
    assert _parse_date_il(None) is None
    assert _parse_date_il("  ") is None


def test_parse_name_address_cell_full():
    """Cell with name + street + city/state/zip should parse correctly."""
    text = "MIDWEST ASSOCIATES, LLC\n804 STEVENS CREEK CT\nFORSYTH IL 62535-0000"
    name, addr = _parse_name_address_cell(text)
    assert name == "MIDWEST ASSOCIATES, LLC"
    assert addr.line1 == "804 STEVENS CREEK CT"
    assert addr.city == "FORSYTH"
    assert addr.state == "IL"
    assert addr.zip == "62535-0000"


def test_parse_name_address_cell_no_zip():
    """Cell with city and state but no zip."""
    text = "SOME COMPANY\n100 MAIN ST\nCHICAGO IL"
    name, addr = _parse_name_address_cell(text)
    assert name == "SOME COMPANY"
    assert addr.line1 == "100 MAIN ST"
    assert addr.city == "CHICAGO"
    assert addr.state == "IL"
    assert addr.zip is None


def test_parse_name_address_cell_name_only():
    """Cell with just a name and no address."""
    name, addr = _parse_name_address_cell("ACME CORP")
    assert name == "ACME CORP"
    assert addr.line1 is None
    assert addr.city is None


def test_parse_name_address_cell_empty():
    """Empty cell should return empty name and address."""
    name, addr = _parse_name_address_cell("")
    assert name == ""
    assert addr.line1 is None


def test_build_scraped_filings(search_html):
    """Parsed results should convert to ScrapedFiling objects."""
    results = parse_il_results(search_html)
    filings = _build_scraped_filings(results)

    assert len(filings) == 3

    f1 = filings[0]
    assert f1.jurisdiction == "IL"
    assert f1.filing_number == "028613725"
    assert f1.filing_type == "initial"
    assert f1.filing_category == "ucc"
    assert f1.filing_date == date(2022, 6, 22)
    assert f1.status == "active"
    assert len(f1.debtors) == 1
    assert f1.debtors[0].name == "MIDWEST ASSOCIATES, LLC"
    assert f1.debtors[0].name_type == "organization"
    assert f1.debtors[0].address.city == "FORSYTH"
    assert f1.debtors[0].address.state == "IL"
    assert len(f1.secured_parties) == 1
    assert f1.secured_parties[0].name == "DEERE & COMPANY"
    assert f1.secured_parties[0].address.state == "IA"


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
    assert "028613725" in filing_numbers
    assert "027771254" in filing_numbers
    assert "005419506" in filing_numbers
