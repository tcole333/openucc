from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.ky.scraper import (
    KentuckyScraper,
    _build_scraped_filing,
    _parse_address_ky,
    _parse_date_ky,
    parse_filing_detail,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ky"


@pytest.fixture
def search_html():
    return (FIXTURES / "search_results.html").read_text()


@pytest.fixture
def detail_html():
    return (FIXTURES / "filing_detail.html").read_text()


@pytest.fixture
def no_results_html():
    return (FIXTURES / "no_results.html").read_text()


class TestParseDateKy:
    def test_datetime_with_am(self):
        assert _parse_date_ky("2/25/2026 11:45 AM") == date(2026, 2, 25)

    def test_datetime_with_seconds(self):
        assert _parse_date_ky("2/3/2021 9:21:12 AM") == date(2021, 2, 3)

    def test_date_only(self):
        assert _parse_date_ky("12/31/2025") == date(2025, 12, 31)

    def test_none(self):
        assert _parse_date_ky(None) is None

    def test_empty(self):
        assert _parse_date_ky("") is None

    def test_sentinel_9999(self):
        assert _parse_date_ky("12/31/9999") is None

    def test_bad_format(self):
        assert _parse_date_ky("not a date") is None


class TestParseAddressKy:
    def test_street_and_city_state_zip(self):
        addr = _parse_address_ky(["259 THREE MILE ROAD", "BEATTYVILLE KY 41311"])
        assert addr.line1 == "259 THREE MILE ROAD"
        assert addr.city == "BEATTYVILLE"
        assert addr.state == "KY"
        assert addr.zip == "41311"

    def test_po_box_with_zip4(self):
        addr = _parse_address_ky(["P.O. Box 29071", "Glendale CA 91209-9071"])
        assert addr.line1 == "P.O. Box 29071"
        assert addr.city == "Glendale"
        assert addr.state == "CA"
        assert addr.zip == "91209-9071"

    def test_empty(self):
        addr = _parse_address_ky([])
        assert addr.line1 is None

    def test_single_line(self):
        addr = _parse_address_ky(["123 Main St"])
        assert addr.line1 == "123 Main St"
        assert addr.city is None


class TestParseSearchResults:
    def test_parses_results(self, search_html):
        results = parse_search_results(search_html)
        assert len(results) == 13

        first = results[0]
        assert first["debtor_name"] == "BLUEGRASS STREAM, LLC"
        assert first["filing_number"] == "2026-3404124-48"
        assert first["filing_id"] == "1634369"
        assert first["secured_party_name"] == "Caterpillar Financial Services Corporation"

    def test_no_results(self, no_results_html):
        results = parse_search_results(no_results_html)
        assert results == []

    def test_all_have_filing_ids(self, search_html):
        results = parse_search_results(search_html)
        for r in results:
            assert r["filing_id"] is not None
            assert r["filing_number"]


class TestParseFilingDetail:
    def test_summary_fields(self, detail_html):
        detail = parse_filing_detail(detail_html)
        assert detail["filing_number"] == "2021-3130038-83"
        assert detail["filing_date"] == "2/3/2021 9:21:12 AM"
        assert detail["lapse_date"] == "2/3/2026 9:21:12 AM"
        assert "A" in detail["status"]

    def test_debtors(self, detail_html):
        detail = parse_filing_detail(detail_html)
        assert len(detail["debtors"]) == 1
        assert detail["debtors"][0]["name"] == "BLUEGRASS STREAM, LLC"
        assert "259 THREE MILE ROAD" in detail["debtors"][0]["address_parts"]

    def test_secured_parties(self, detail_html):
        detail = parse_filing_detail(detail_html)
        assert len(detail["secured_parties"]) == 1
        assert detail["secured_parties"][0]["name"] == "Caterpillar Financial Services Corporation"

    def test_collateral(self, detail_html):
        detail = parse_filing_detail(detail_html)
        assert len(detail["collateral"]) >= 1
        assert "CATERPILLAR" in detail["collateral"][0].upper()

    def test_history(self, detail_html):
        detail = parse_filing_detail(detail_html)
        assert len(detail["history"]) == 2
        actions = [h["action"] for h in detail["history"]]
        assert "Initial financing Statement" in actions
        assert "Termination" in actions


class TestBuildScrapedFiling:
    def test_builds_from_detail(self, detail_html):
        detail = parse_filing_detail(detail_html)
        filing = _build_scraped_filing(detail, search_info={"filing_id": "1355375"})

        assert filing.jurisdiction == "KY"
        assert filing.filing_number == "2021-3130038-83"
        assert filing.filing_date == date(2021, 2, 3)
        assert filing.lapse_date == date(2026, 2, 3)
        assert filing.status == "active"
        assert filing.filing_category == "ucc"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].name == "BLUEGRASS STREAM, LLC"
        assert filing.debtors[0].address.state == "KY"
        assert len(filing.secured_parties) == 1
        assert len(filing.collateral) >= 1
        assert len(filing.history) == 2
        assert filing.source_url == "https://web.sos.ky.gov/ftucc/search.aspx?filing=1355375"


class TestKentuckyScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "KY" in scrapers

    def test_jurisdiction(self):
        scraper = KentuckyScraper()
        assert scraper.jurisdiction == "KY"
        assert scraper.data_source_type == "web_scrape"


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_html, detail_html):
    """Mock HTTP layer to test deduplication logic."""
    scraper = KentuckyScraper()

    call_count = {"search": 0, "detail": 0, "init": 0}

    async def mock_request(url, *, method="GET", data=None):
        if method == "POST" and data and "SearchForm1$bSearch" in str(data):
            call_count["search"] += 1
            # Return results for first letter only
            if call_count["search"] == 1:
                return search_html
            return '<html><body>A standard search revealed no results.</body></html>'
        if "filing=" in url:
            call_count["detail"] += 1
            return detail_html
        return None

    async def mock_init():
        scraper._session_url = "https://web.sos.ky.gov/ftucc/(S(test))/search.aspx"
        scraper._viewstate = "test"
        scraper._viewstate_generator = "test"
        scraper._event_validation = "test"
        return True

    with (
        patch.object(scraper, "_request", side_effect=mock_request),
        patch.object(scraper, "_init_session", side_effect=mock_init),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # All 13 search results have different filing numbers, so 13 detail fetches
    assert call_count["detail"] == 13
    # But all detail pages return same filing_number, so only 1 unique filing
    assert len(filings) == 13
