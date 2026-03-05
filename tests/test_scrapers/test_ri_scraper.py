from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.ri.scraper import (
    RhodeIslandScraper,
    _build_scraped_filings,
    _parse_date_ri,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ri"


@pytest.fixture
def search_html():
    return (FIXTURES / "search_results.html").read_text()


@pytest.fixture
def no_results_html():
    return (FIXTURES / "no_results.html").read_text()


class TestParseDateRi:
    def test_standard_format(self):
        assert _parse_date_ri("03/18/2009") == date(2009, 3, 18)

    def test_none(self):
        assert _parse_date_ri(None) is None

    def test_empty(self):
        assert _parse_date_ri("") is None

    def test_sentinel_9999(self):
        assert _parse_date_ri("12/31/9999") is None

    def test_bad_format(self):
        assert _parse_date_ri("not a date") is None


class TestParseSearchResults:
    def test_parses_results(self, search_html):
        results = parse_search_results(search_html)
        assert len(results) > 0

        first = results[0]
        assert first["name"] == "CVS PHARMACY, INC."
        assert first["name_type"] == "DEBTOR"
        assert first["filing_number"] == "200907303910"
        assert first["original_filing_number"] == "200907303910"
        assert first["filing_date"] == "03/18/2009"
        assert first["ucc1_id"] == "169177"

    def test_no_results(self, no_results_html):
        results = parse_search_results(no_results_html)
        assert results == []

    def test_all_have_filing_numbers(self, search_html):
        results = parse_search_results(search_html)
        for r in results:
            assert r["filing_number"]
            assert r["name"]

    def test_has_filing_types(self, search_html):
        results = parse_search_results(search_html)
        types = {r["filing_type_raw"] for r in results}
        assert "UCC-1" in types


class TestBuildScrapedFilings:
    def test_builds_from_search_results(self, search_html):
        results = parse_search_results(search_html)
        filings = _build_scraped_filings(results)
        assert len(filings) > 0

        # Check first filing
        initial = next(f for f in filings if f.filing_type == "initial")
        assert initial.jurisdiction == "RI"
        assert initial.filing_category == "ucc"
        assert initial.filing_date is not None
        assert len(initial.debtors) == 1
        assert initial.debtors[0].name == "CVS PHARMACY, INC."
        assert initial.debtors[0].address.city == "WOONSOCKET"
        assert initial.debtors[0].address.state == "RI"

    def test_dedup_by_filing_number(self, search_html):
        results = parse_search_results(search_html)
        filings = _build_scraped_filings(results)
        filing_numbers = [f.filing_number for f in filings]
        assert len(filing_numbers) == len(set(filing_numbers))

    def test_original_filing_number_set_for_amendments(self, search_html):
        results = parse_search_results(search_html)
        filings = _build_scraped_filings(results)
        amendments = [f for f in filings if f.filing_type != "initial"]
        for a in amendments:
            assert a.original_filing_number is not None

    def test_filing_type_normalization(self, search_html):
        results = parse_search_results(search_html)
        filings = _build_scraped_filings(results)
        types = {f.filing_type for f in filings}
        # Should have normalized types
        assert "initial" in types


class TestRhodeIslandScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "RI" in scrapers

    def test_jurisdiction(self):
        scraper = RhodeIslandScraper()
        assert scraper.jurisdiction == "RI"
        assert scraper.data_source_type == "web_scrape"


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_html, no_results_html):
    """Mock HTTP layer to test deduplication logic."""
    scraper = RhodeIslandScraper()

    call_count = {"search": 0}

    async def mock_search(prefix):
        call_count["search"] += 1
        if prefix == "CV":
            return parse_search_results(search_html)
        return []

    async def mock_init():
        return True

    with (
        patch.object(scraper, "_search_org", side_effect=mock_search),
        patch.object(scraper, "_init_session", side_effect=mock_init),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # 676 alpha pairs (AA-ZZ) + 100 digit pairs (00-99) = 776 searches
    assert call_count["search"] == 776
    # All filings from the CV prefix should be deduped by filing_number
    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))
    assert len(filings) > 0
