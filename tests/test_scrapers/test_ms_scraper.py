from datetime import date
from pathlib import Path

import pytest

from openucc.scrapers.ms.scraper import (
    MississippiScraper,
    _build_scraped_filing,
    _parse_address_ms,
    _parse_date_ms,
    parse_filing_chain,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ms"


@pytest.fixture
def search_results_html():
    return (FIXTURES / "search_standard_results.html").read_text()


@pytest.fixture
def filing_detail_html():
    return (FIXTURES / "filing_detail.html").read_text()


@pytest.fixture
def filing_chain_html():
    return (FIXTURES / "filing_detail_chain.html").read_text()


class TestParseDateMs:
    def test_short_format(self):
        assert _parse_date_ms("5/19/2006") == date(2006, 5, 19)

    def test_with_time(self):
        assert _parse_date_ms("02/23/2011 8:41 AM") == date(2011, 2, 23)

    def test_none(self):
        assert _parse_date_ms(None) is None

    def test_empty(self):
        assert _parse_date_ms("") is None

    def test_bad_format(self):
        assert _parse_date_ms("not a date") is None


class TestParseAddressMs:
    def test_full_address(self):
        addr = _parse_address_ms("417 20TH ST N, BIRMINGHAM, AL, 35203")
        assert addr.line1 == "417 20TH ST N"
        assert addr.city == "BIRMINGHAM"
        assert addr.state == "AL"
        assert addr.zip == "35203"

    def test_with_zip4(self):
        addr = _parse_address_ms("400 E Adams Ave, Greenwood, MS, 38930-3104")
        assert addr.line1 == "400 E Adams Ave"
        assert addr.city == "Greenwood"
        assert addr.state == "MS"
        assert addr.zip == "38930-3104"

    def test_empty_address(self):
        addr = _parse_address_ms(", , ,")
        assert addr.line1 is None
        assert addr.city is None

    def test_empty_string(self):
        addr = _parse_address_ms("")
        assert addr.line1 is None

    def test_none(self):
        addr = _parse_address_ms(None)
        assert addr.line1 is None


class TestParseSearchResults:
    def test_parses_results(self, search_results_html):
        results = parse_search_results(search_results_html)
        assert len(results) == 2

    def test_first_result(self, search_results_html):
        results = parse_search_results(search_results_html)
        first = results[0]
        assert first["file_number"] == "20110324961B"
        assert "02/23/2011" in first["filing_date"]
        assert first["name"] == "Deere & Company"
        assert first["filing_chain_id"] is not None


class TestParseFilingChain:
    def test_single_filing(self, filing_detail_html):
        chain = parse_filing_chain(filing_detail_html)
        assert chain["filing_type"] is not None
        assert len(chain["filings"]) == 1

        filing = chain["filings"][0]
        assert filing["file_number"] == "20254613500A"
        assert filing["filing_type"] == "UCC1 - Public Finance"
        assert len(filing["parties"]) == 4

    def test_chain_with_amendments(self, filing_chain_html):
        chain = parse_filing_chain(filing_chain_html)
        assert len(chain["filings"]) == 4

        # Initial filing
        initial = chain["filings"][0]
        assert initial["file_number"] == "20060108516M"
        assert initial["filing_type"] == "UCC1 - Financing Statement"
        assert initial["lapse_date"] == "5/19/2031"

        # Debtors in initial
        debtors = [p for p in initial["parties"] if p["record_type"] == "Debtor"]
        assert len(debtors) == 2
        assert debtors[0]["name"] == "Porter, John"
        assert "400 E Adams Ave" in debtors[0]["address"]

        # Secured party
        sps = [p for p in initial["parties"] if p["record_type"] == "SecuredParty"]
        assert len(sps) == 1
        assert sps[0]["name"] == "Deere & Company"

    def test_amendment_has_assignor(self, filing_chain_html):
        chain = parse_filing_chain(filing_chain_html)
        continuation = chain["filings"][1]
        assert continuation["filing_type"] == "UCC3 - Amendment Continuation"
        assignors = [p for p in continuation["parties"] if p["record_type"] == "Assignor"]
        assert len(assignors) == 1

    def test_termination_has_no_parties(self, filing_chain_html):
        chain = parse_filing_chain(filing_chain_html)
        termination = chain["filings"][3]
        assert termination["filing_type"] == "UCC3 - Amendment Termination"
        assert len(termination["parties"]) == 0


class TestBuildScrapedFiling:
    def test_single_filing_chain(self, filing_detail_html):
        chain = parse_filing_chain(filing_detail_html)
        filing = _build_scraped_filing(chain)
        assert filing is not None
        assert filing.jurisdiction == "MS"
        assert filing.filing_number == "20254613500A"
        assert filing.filing_type == "initial"
        assert filing.filing_category == "ucc"
        assert filing.filing_date == date(2025, 6, 2)
        assert filing.lapse_date == date(2055, 6, 2)
        assert len(filing.debtors) == 2
        assert filing.debtors[0].name == "REGIONS FINANCIAL"
        assert filing.debtors[0].address.city == "BIRMINGHAM"
        assert len(filing.secured_parties) == 2
        assert filing.secured_parties[0].name == "M WASHINGTON LIVING ESTATE TRUST"

    def test_chain_with_amendments(self, filing_chain_html):
        chain = parse_filing_chain(filing_chain_html)
        filing = _build_scraped_filing(chain)
        assert filing is not None
        assert filing.filing_number == "20060108516M"
        assert filing.filing_type == "initial"
        assert filing.status == "terminated"  # Has termination in chain
        assert len(filing.history) == 3  # 3 amendments

    def test_empty_chain(self):
        filing = _build_scraped_filing({"filings": []})
        assert filing is None


class TestMississippiScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import get_scraper

        scraper = get_scraper("MS")
        assert scraper.jurisdiction == "MS"

    def test_attributes(self):
        scraper = MississippiScraper()
        assert scraper.jurisdiction == "MS"
        assert scraper.data_source_type == "web_scrape"
        assert scraper.tier == 2
