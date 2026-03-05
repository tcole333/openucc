from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.al.scraper import (
    AlabamaScraper,
    _build_scraped_filing,
    _parse_date_al,
    _parse_party_info,
    parse_filing_detail,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "al"


@pytest.fixture
def search_results_html():
    return (FIXTURES / "search_results.html").read_text()


@pytest.fixture
def filing_detail_html():
    return (FIXTURES / "filing_detail.html").read_text()


@pytest.fixture
def no_results_html():
    return (FIXTURES / "no_results.html").read_text()


class TestParseDateAl:
    def test_date_with_time(self):
        assert _parse_date_al("3-11-2021 1:57 PM") == date(2021, 3, 11)

    def test_date_only(self):
        assert _parse_date_al("3-11-2026") == date(2026, 3, 11)

    def test_none(self):
        assert _parse_date_al(None) is None

    def test_empty(self):
        assert _parse_date_al("") is None

    def test_whitespace(self):
        assert _parse_date_al("   ") is None

    def test_sentinel_9999(self):
        assert _parse_date_al("12-31-9999") is None

    def test_bad_format(self):
        assert _parse_date_al("not a date") is None

    def test_extra_spaces(self):
        assert _parse_date_al("3-11-2021   1:57  PM") == date(2021, 3, 11)


class TestParsePartyInfo:
    def test_full_address(self):
        name, addr = _parse_party_info(
            "TOYOTA MOTOR MANUFACTURING, ALABAMA, INC.|"
            "2 NORTH JACKSON ST SUITE 605|"
            "MONTGOMERY, AL 36104"
        )
        assert name == "TOYOTA MOTOR MANUFACTURING, ALABAMA, INC."
        assert addr.line1 == "2 NORTH JACKSON ST SUITE 605"
        assert addr.city == "MONTGOMERY"
        assert addr.state == "AL"
        assert addr.zip == "36104"

    def test_po_box_with_zip4(self):
        name, addr = _parse_party_info(
            "TOYOTA INDUSTRIES COMMERCIAL FINANCE, INC.|"
            "P.O. BOX 9050|"
            "DALLAS, TX 75019-9050"
        )
        assert name == "TOYOTA INDUSTRIES COMMERCIAL FINANCE, INC."
        assert addr.line1 == "P.O. BOX 9050"
        assert addr.city == "DALLAS"
        assert addr.state == "TX"
        assert addr.zip == "75019-9050"

    def test_name_only(self):
        name, addr = _parse_party_info("SOME COMPANY")
        assert name == "SOME COMPANY"
        assert addr.line1 is None

    def test_name_and_city_state_zip(self):
        name, addr = _parse_party_info("ACME INC|SPRINGFIELD, IL 62701")
        assert name == "ACME INC"
        assert addr.city == "SPRINGFIELD"
        assert addr.state == "IL"
        assert addr.zip == "62701"

    def test_empty(self):
        name, addr = _parse_party_info("")
        assert name == ""

    def test_city_state_no_zip(self):
        name, addr = _parse_party_info("FOO|123 MAIN ST|BIRMINGHAM, AL")
        assert name == "FOO"
        assert addr.line1 == "123 MAIN ST"
        assert addr.city == "BIRMINGHAM"
        assert addr.state == "AL"
        assert addr.zip is None


class TestParseSearchResults:
    def test_parses_results(self, search_results_html):
        results = parse_search_results(search_results_html)
        assert len(results) == 25

    def test_first_result(self, search_results_html):
        results = parse_search_results(search_results_html)
        first = results[0]
        assert first["filing_number"] == "23-0205927"
        assert first["debtor_name"] == "TOYOTA ADVANCED LOGISTICS NORTH AMERICA INC"
        assert first["secured_party_name"] == "ADOR/COLLECTION SERVICES DIVISION"
        assert first["filing_type_raw"] == "State Tax"

    def test_business_filing(self, search_results_html):
        results = parse_search_results(search_results_html)
        business = [r for r in results if r["filing_type_raw"] == "Business"]
        assert len(business) > 0

    def test_state_tax_filing(self, search_results_html):
        results = parse_search_results(search_results_html)
        tax = [r for r in results if r["filing_type_raw"] == "State Tax"]
        assert len(tax) >= 2

    def test_no_results(self, no_results_html):
        results = parse_search_results(no_results_html)
        assert results == []


class TestParseFilingDetail:
    def test_parses_detail(self, filing_detail_html):
        detail = parse_filing_detail(filing_detail_html)
        assert detail is not None
        assert detail["filing_type_raw"] == "Business"
        assert "3-11-2021" in detail["filing_date"]
        assert detail["status"] == "Active"
        assert detail["expiration_date"] == "3-11-2026"

    def test_debtor_info(self, filing_detail_html):
        detail = parse_filing_detail(filing_detail_html)
        assert "TOYOTA MOTOR MANUFACTURING" in detail["debtor_info"]

    def test_secured_party_info(self, filing_detail_html):
        detail = parse_filing_detail(filing_detail_html)
        assert "TOYOTA INDUSTRIES COMMERCIAL FINANCE" in detail["secured_party_info"]

    def test_no_results(self, no_results_html):
        detail = parse_filing_detail(no_results_html)
        assert detail is None


class TestBuildScrapedFiling:
    def test_from_search_only(self):
        search_info = {
            "filing_number": "21-7115060",
            "debtor_name": "TOYOTA MOTOR MANUFACTURING, ALABAMA, INC.",
            "secured_party_name": "TOYOTA INDUSTRIES COMMERCIAL FINANCE, INC.",
            "filing_type_raw": "Business",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.jurisdiction == "AL"
        assert filing.filing_number == "21-7115060"
        assert filing.filing_type == "initial"
        assert filing.filing_category == "ucc"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].name == "TOYOTA MOTOR MANUFACTURING, ALABAMA, INC."
        assert len(filing.secured_parties) == 1

    def test_from_search_with_detail(self, filing_detail_html):
        search_info = {
            "filing_number": "21-7115060",
            "debtor_name": "TOYOTA MOTOR MANUFACTURING, ALABAMA, INC.",
            "secured_party_name": "TOYOTA INDUSTRIES COMMERCIAL FINANCE, INC.",
            "filing_type_raw": "Business",
        }
        detail = parse_filing_detail(filing_detail_html)
        filing = _build_scraped_filing(search_info, detail)
        assert filing.filing_date == date(2021, 3, 11)
        assert filing.lapse_date == date(2026, 3, 11)
        assert filing.status == "active"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].address.city == "MONTGOMERY"
        assert filing.debtors[0].address.state == "AL"
        assert len(filing.secured_parties) == 1
        assert filing.secured_parties[0].address.city == "DALLAS"
        assert filing.secured_parties[0].address.state == "TX"

    def test_state_tax_category(self):
        search_info = {
            "filing_number": "23-0205927",
            "debtor_name": "SOME DEBTOR",
            "secured_party_name": "ADOR",
            "filing_type_raw": "State Tax",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.filing_type == "tax_lien"
        assert filing.filing_category == "state_tax_lien"

    def test_federal_tax_category(self):
        search_info = {
            "filing_number": "99-1234567",
            "debtor_name": "SOME DEBTOR",
            "secured_party_name": "IRS",
            "filing_type_raw": "Federal Tax",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.filing_type == "tax_lien"
        assert filing.filing_category == "federal_tax_lien"

    def test_source_url(self):
        search_info = {
            "filing_number": "21-7115060",
            "debtor_name": "X",
            "secured_party_name": "Y",
            "filing_type_raw": "Business",
        }
        filing = _build_scraped_filing(search_info)
        assert "21-7115060" in filing.source_url

    def test_raw_data_preserved(self, filing_detail_html):
        search_info = {
            "filing_number": "21-7115060",
            "debtor_name": "X",
            "secured_party_name": "Y",
            "filing_type_raw": "Business",
        }
        detail = parse_filing_detail(filing_detail_html)
        filing = _build_scraped_filing(search_info, detail)
        assert "detail" in filing.raw_data
        assert filing.raw_data["filing_number"] == "21-7115060"


class TestAlabamaScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "AL" in scrapers

    def test_jurisdiction(self):
        scraper = AlabamaScraper()
        assert scraper.jurisdiction == "AL"
        assert scraper.data_source_type == "web_scrape"
        assert scraper.tier == 2


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_results_html, filing_detail_html):
    """Mock HTTP layer to test deduplication across overlapping prefix results."""
    scraper = AlabamaScraper()

    # Return the same 25 results for both Z and ZA — should dedup
    results = parse_search_results(search_results_html)
    small_results = results[:10]  # Under threshold, won't subdivide

    async def mock_search(prefix):
        if prefix in ("Z", "Y"):
            return list(small_results)
        return []

    async def mock_detail(filing_number):
        return parse_filing_detail(filing_detail_html)

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_get_detail", side_effect=mock_detail),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # Both Y and Z return same 10 results — should dedup to 10
    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))
    assert len(filings) == 10
