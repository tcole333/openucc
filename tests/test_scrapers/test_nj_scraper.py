from datetime import date
from pathlib import Path

import pytest

from openucc.scrapers.nj.scraper import (
    NewJerseyScraper,
    _build_scraped_filing,
    _extract_aspnet_fields,
    _parse_date_nj,
    _parse_total_count,
    parse_ind_results,
    parse_org_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "nj"


@pytest.fixture
def org_results_html():
    return (FIXTURES / "search_results_org_wells_fargo.html").read_text()


@pytest.fixture
def org_results_page2_html():
    return (FIXTURES / "search_results_org_wells_fargo_page2.html").read_text()


@pytest.fixture
def ind_results_html():
    return (FIXTURES / "search_results_individual_smith_john.html").read_text()


@pytest.fixture
def no_results_html():
    return (FIXTURES / "search_results_no_results.html").read_text()


@pytest.fixture
def search_form_html():
    return (FIXTURES / "noncertifiedsearch_page.html").read_text()


@pytest.fixture
def org_acme_lapsed_html():
    return (FIXTURES / "search_results_org_acme_lapsed.html").read_text()


class TestParseDateNj:
    def test_standard_format(self):
        assert _parse_date_nj("05/02/1995") == date(1995, 5, 2)

    def test_with_time(self):
        assert _parse_date_nj("5/2/1995 12:00:00 AM") == date(1995, 5, 2)

    def test_none(self):
        assert _parse_date_nj(None) is None

    def test_empty(self):
        assert _parse_date_nj("") is None

    def test_bad_format(self):
        assert _parse_date_nj("not a date") is None


class TestExtractAspnetFields:
    def test_extracts_viewstate(self, search_form_html):
        fields = _extract_aspnet_fields(search_form_html)
        assert "__VIEWSTATE" in fields
        assert len(fields["__VIEWSTATE"]) > 100

    def test_extracts_from_results(self, org_results_html):
        fields = _extract_aspnet_fields(org_results_html)
        assert "__VIEWSTATE" in fields


class TestParseOrgResults:
    def test_parses_results(self, org_results_html):
        results = parse_org_results(org_results_html)
        assert len(results) == 10

    def test_first_result(self, org_results_html):
        results = parse_org_results(org_results_html)
        first = results[0]
        assert first["org_name"] == "WELLS FARGO BANK NATIONAL ASSOCIATION"
        assert first["city"] == "DENVER"
        assert first["filing_number"] == "1632399"
        assert first["filing_status"] == "Active"
        assert first["filing_date"] == "05/02/1995"

    def test_page2_results(self, org_results_page2_html):
        results = parse_org_results(org_results_page2_html)
        assert len(results) > 0

    def test_no_results(self, no_results_html):
        results = parse_org_results(no_results_html)
        assert results == []

    def test_lapsed_results(self, org_acme_lapsed_html):
        results = parse_org_results(org_acme_lapsed_html)
        assert len(results) > 0
        statuses = {r["filing_status"] for r in results}
        assert "Active" in statuses or "Lapsed" in statuses


class TestParseIndResults:
    def test_parses_results(self, ind_results_html):
        results = parse_ind_results(ind_results_html)
        assert len(results) == 10

    def test_first_result(self, ind_results_html):
        results = parse_ind_results(ind_results_html)
        first = results[0]
        assert first["last_name"] == "SMITH"
        assert first["first_name"] == "JOHN"
        assert first["filing_number"] == "51656300"
        assert first["filing_status"] == "Active"


class TestParseTotalCount:
    def test_extracts_count(self, org_results_html):
        count = _parse_total_count(org_results_html)
        assert count == 16

    def test_individual_count(self, ind_results_html):
        count = _parse_total_count(ind_results_html)
        assert count == 11

    def test_no_count(self, no_results_html):
        count = _parse_total_count(no_results_html)
        assert count == 0


class TestBuildScrapedFiling:
    def test_org_filing(self):
        result = {
            "org_name": "WELLS FARGO BANK, N.A.",
            "city": "BLOOMFIELD",
            "filing_number": "58179024",
            "filing_status": "Active",
            "filing_date": "01/07/2026",
        }
        filing = _build_scraped_filing(result)
        assert filing.jurisdiction == "NJ"
        assert filing.filing_number == "58179024"
        assert filing.filing_date == date(2026, 1, 7)
        assert filing.status == "active"
        assert filing.filing_category == "ucc"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].name == "WELLS FARGO BANK, N.A."
        assert filing.debtors[0].name_type == "organization"
        assert filing.debtors[0].address.city == "BLOOMFIELD"

    def test_individual_filing(self):
        result = {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "middle_name": "A",
            "city": "COLUMBUS",
            "filing_number": "51458401",
            "filing_status": "Active",
            "filing_date": "12/16/2015",
        }
        filing = _build_scraped_filing(result)
        assert filing.debtors[0].name == "JOHN A SMITH"
        assert filing.debtors[0].name_type == "individual"
        assert filing.debtors[0].first_name == "JOHN"
        assert filing.debtors[0].last_name == "SMITH"

    def test_lapsed_status(self):
        result = {
            "org_name": "SOME CO",
            "city": "",
            "filing_number": "123",
            "filing_status": "Lapsed",
            "filing_date": "01/01/2020",
        }
        filing = _build_scraped_filing(result)
        assert filing.status == "lapsed"


class TestNewJerseyScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import get_scraper

        scraper = get_scraper("NJ")
        assert scraper.jurisdiction == "NJ"

    def test_attributes(self):
        scraper = NewJerseyScraper()
        assert scraper.jurisdiction == "NJ"
        assert scraper.data_source_type == "web_scrape"
        assert scraper.tier == 3
