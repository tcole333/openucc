from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.sc.scraper import (
    SouthCarolinaScraper,
    _build_scraped_filings,
    _parse_date_sc,
    parse_filing_results,
    parse_name_selection,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sc"


@pytest.fixture
def name_selection_html():
    return (FIXTURES / "name_selection.html").read_text()


@pytest.fixture
def filing_results_html():
    return (FIXTURES / "filing_results.html").read_text()


@pytest.fixture
def no_results_html():
    return (FIXTURES / "no_results.html").read_text()


class TestParseDateSc:
    def test_full_datetime(self):
        assert _parse_date_sc("7/29/2016 2:53:38 PM") == date(2016, 7, 29)

    def test_date_only(self):
        assert _parse_date_sc("9/15/2026") == date(2026, 9, 15)

    def test_none(self):
        assert _parse_date_sc(None) is None

    def test_empty(self):
        assert _parse_date_sc("") is None

    def test_sentinel_9999(self):
        assert _parse_date_sc("12/31/9999") is None

    def test_bad_format(self):
        assert _parse_date_sc("not a date") is None


class TestParseNameSelection:
    def test_parses_names(self, name_selection_html):
        names = parse_name_selection(name_selection_html)
        assert len(names) > 0
        # Each entry is (checkbox_name, debtor_name)
        for cb_name, debtor_name in names:
            assert cb_name
            assert debtor_name

    def test_first_name(self, name_selection_html):
        names = parse_name_selection(name_selection_html)
        debtor_names = [n for _, n in names]
        assert "ABDULRAZAK KHALIL" in debtor_names

    def test_no_results(self, no_results_html):
        names = parse_name_selection(no_results_html)
        assert names == []


class TestParseFilingResults:
    def test_parses_filings(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        assert len(results) > 0

    def test_has_initial_filings(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        initials = [r for r in results if r["is_initial"]]
        assert len(initials) > 0

    def test_has_associated_filings(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        associated = [r for r in results if not r["is_initial"]]
        assert len(associated) > 0

    def test_initial_has_lapse_date(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        initials = [r for r in results if r["is_initial"]]
        # At least some initials should have lapse dates
        with_lapse = [r for r in initials if r["lapse_date"]]
        assert len(with_lapse) > 0

    def test_associated_has_parent(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        associated = [r for r in results if not r["is_initial"]]
        for a in associated:
            assert a["parent_filing_number"] is not None

    def test_filing_number_format(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        for r in results:
            # SC format: YYMMDD-HHMMSSN or similar
            assert r["filing_number"]
            assert "-" in r["filing_number"]

    def test_no_results_page(self, no_results_html):
        results = parse_filing_results(no_results_html)
        assert results == []


class TestBuildScrapedFilings:
    def test_builds_from_results(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(results, ["TEST DEBTOR"], "ZAK")
        assert len(filings) > 0

    def test_filing_attributes(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(results, ["TEST DEBTOR"], "ZAK")
        for f in filings:
            assert f.jurisdiction == "SC"
            assert f.filing_category == "ucc"
            assert f.filing_number
            assert f.filing_type

    def test_dedup_by_filing_number(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(results, ["TEST DEBTOR"], "ZAK")
        filing_numbers = [f.filing_number for f in filings]
        assert len(filing_numbers) == len(set(filing_numbers))

    def test_initial_filing_type(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(results, ["TEST DEBTOR"], "ZAK")
        initials = [f for f in filings if f.filing_type == "initial"]
        assert len(initials) > 0

    def test_original_filing_number_set(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(results, ["TEST DEBTOR"], "ZAK")
        amendments = [f for f in filings if f.filing_type != "initial"]
        for a in amendments:
            assert a.original_filing_number is not None

    def test_debtor_names_in_raw_data(self, filing_results_html):
        results = parse_filing_results(filing_results_html)
        filings = _build_scraped_filings(
            results, ["DEBTOR A", "DEBTOR B"], "ZAK"
        )
        for f in filings:
            assert "debtor_names" in f.raw_data
            assert f.raw_data["debtor_names"] == ["DEBTOR A", "DEBTOR B"]


class TestSouthCarolinaScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "SC" in scrapers

    def test_jurisdiction(self):
        scraper = SouthCarolinaScraper()
        assert scraper.jurisdiction == "SC"
        assert scraper.data_source_type == "web_scrape"
        assert scraper.tier == 3


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(
    name_selection_html, filing_results_html, no_results_html
):
    """Mock HTTP layer to test deduplication logic."""
    scraper = SouthCarolinaScraper()

    call_count = {"search": 0}

    async def mock_search_and_get(prefix):
        call_count["search"] += 1
        if prefix == "ZA":
            filing_results = parse_filing_results(filing_results_html)
            names = parse_name_selection(name_selection_html)
            debtor_names = [n for _, n in names]
            return filing_results, debtor_names
        return [], []

    async def mock_init():
        return True

    with (
        patch.object(
            scraper, "_search_and_get_filings", side_effect=mock_search_and_get
        ),
        patch.object(scraper, "_init_session", side_effect=mock_init),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    # 676 2-letter prefix searches
    assert call_count["search"] == 676
    # All filings deduped by filing_number
    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))
    assert len(filings) > 0
