import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from openucc.scrapers.ok.scraper import (
    OklahomaScraper,
    _build_scraped_filing,
    _parse_date_ok,
    parse_detail,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ok"


@pytest.fixture
def search_response():
    return json.loads((FIXTURES / "search_response_toyota_debtor_page1.json").read_text())


@pytest.fixture
def detail_uc1():
    return json.loads((FIXTURES / "detail_response_uc1.json").read_text())


@pytest.fixture
def detail_twf():
    return json.loads((FIXTURES / "detail_response_twf.json").read_text())


@pytest.fixture
def no_results():
    return json.loads((FIXTURES / "search_response_no_results.json").read_text())


class TestParseDateOk:
    def test_standard(self):
        assert _parse_date_ok("12/05/2018") == date(2018, 12, 5)

    def test_none(self):
        assert _parse_date_ok(None) is None

    def test_empty(self):
        assert _parse_date_ok("") is None

    def test_whitespace(self):
        assert _parse_date_ok("   ") is None

    def test_sentinel_9999(self):
        assert _parse_date_ok("12/31/9999") is None

    def test_bad_format(self):
        assert _parse_date_ok("not a date") is None


class TestParseSearchResults:
    def test_parses_results(self, search_response):
        results = parse_search_results(search_response)
        assert len(results) == 25

    def test_first_result(self, search_response):
        results = parse_search_results(search_response)
        first = results[0]
        assert first["instrument_number"] == "20181205021218510"
        assert first["doc_type"] == "TWF"
        assert first["debtor_name"] == "TOYOTA OF TULSA INC"
        assert first["secured_party_name"] == "TOYOTA MOTOR CREDIT CORPORATION"
        assert first["rec_date"] == "12/05/2018"

    def test_uc1_has_collateral(self, search_response):
        results = parse_search_results(search_response)
        uc1s = [r for r in results if r["doc_type"] == "UC1"]
        with_collat = [r for r in uc1s if r["collateral"]]
        assert len(with_collat) > 0

    def test_ref_numbers(self, search_response):
        results = parse_search_results(search_response)
        with_refs = [r for r in results if r["ref_numbers"]]
        assert len(with_refs) > 0
        assert with_refs[0]["ref_numbers"][0] == "198902131243000"

    def test_no_results(self, no_results):
        results = parse_search_results(no_results)
        assert results == []

    def test_total_pages(self, search_response):
        assert search_response["count"] == 2


class TestParseDetail:
    def test_uc1_detail(self, detail_uc1):
        detail = parse_detail(detail_uc1)
        assert detail is not None
        assert detail["doc_type"] == "UC1"
        assert detail["rec_date"] == "02/05/2009"
        assert "520 GALLON STORAGE TANK" in detail["collateral"]
        assert len(detail["debtors"]) == 1
        assert detail["debtors"][0] == "TOYOTA OF MUSKOGEE"
        assert len(detail["secured_parties"]) == 1
        assert detail["secured_parties"][0] == "WINDWARD PETROLEUM INC"

    def test_twf_detail_multiple_debtors(self, detail_twf):
        detail = parse_detail(detail_twf)
        assert detail is not None
        assert detail["doc_type"] == "TWF"
        assert len(detail["debtors"]) == 2
        assert "J AND D ACQUISITIONS INC" in detail["debtors"]
        assert "TOYOTA OF TULSA INC" in detail["debtors"]
        assert len(detail["secured_parties"]) == 1

    def test_twf_ref_numbers(self, detail_twf):
        detail = parse_detail(detail_twf)
        assert detail["ref_numbers"] == ["198902131243000"]

    def test_no_results(self, no_results):
        detail = parse_detail(no_results)
        assert detail is None


class TestBuildScrapedFiling:
    def test_from_search_only(self):
        search_info = {
            "instrument_number": "200902216186900",
            "did": "DOCCD-200902216186900-UC1",
            "doc_type": "UC1",
            "rec_date": "02/05/2009",
            "debtor_name": "TOYOTA OF MUSKOGEE",
            "secured_party_name": "WINDWARD PETROLEUM INC",
            "collateral": "520 GALLON STORAGE TANK...",
            "ref_numbers": [],
        }
        filing = _build_scraped_filing(search_info)
        assert filing.jurisdiction == "OK"
        assert filing.filing_number == "200902216186900"
        assert filing.filing_type == "initial"
        assert filing.filing_category == "ucc"
        assert filing.filing_date == date(2009, 2, 5)
        assert len(filing.debtors) == 1
        assert len(filing.secured_parties) == 1

    def test_with_detail(self, detail_twf):
        search_info = {
            "instrument_number": "20181205021218510",
            "did": "DOCCD-20181205021218510-TWF",
            "doc_type": "TWF",
            "rec_date": "12/05/2018",
            "debtor_name": "TOYOTA OF TULSA INC",
            "secured_party_name": "TOYOTA MOTOR CREDIT CORPORATION",
            "collateral": "",
            "ref_numbers": ["198902131243000"],
        }
        detail = parse_detail(detail_twf)
        filing = _build_scraped_filing(search_info, detail)
        assert filing.filing_type == "termination"
        assert len(filing.debtors) == 2  # Detail has both debtors
        assert filing.original_filing_number == "198902131243000"

    def test_federal_tax_lien(self):
        search_info = {
            "instrument_number": "123456",
            "did": "DOCCD-123456-TL1",
            "doc_type": "TL1",
            "rec_date": "01/01/2024",
            "debtor_name": "SOME TAXPAYER",
            "secured_party_name": "IRS",
            "collateral": "",
            "ref_numbers": [],
        }
        filing = _build_scraped_filing(search_info)
        assert filing.filing_type == "federal_tax_lien"
        assert filing.filing_category == "federal_tax_lien"

    def test_collateral_from_detail(self, detail_uc1):
        search_info = {
            "instrument_number": "200902216186900",
            "did": "DOCCD-200902216186900-UC1",
            "doc_type": "UC1",
            "rec_date": "02/05/2009",
            "debtor_name": "TOYOTA OF MUSKOGEE",
            "secured_party_name": "WINDWARD PETROLEUM INC",
            "collateral": "520 GALLON STORAGE TANK...",
            "ref_numbers": [],
        }
        detail = parse_detail(detail_uc1)
        filing = _build_scraped_filing(search_info, detail)
        assert any("GRACO PUMPS" in c.description for c in filing.collateral)


class TestOklahomaScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "OK" in scrapers

    def test_jurisdiction(self):
        scraper = OklahomaScraper()
        assert scraper.jurisdiction == "OK"
        assert scraper.data_source_type == "json_api"
        assert scraper.tier == 2


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_response, detail_uc1):
    """Mock JSON API to test deduplication across overlapping prefix results."""
    scraper = OklahomaScraper()

    results = parse_search_results(search_response)
    small_results = results[:5]

    async def mock_search(prefix, page=1):
        if prefix in ("Y", "Z") and page == 1:
            return list(small_results), 1
        return [], 0

    async def mock_detail(did):
        return parse_detail(detail_uc1)

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_get_detail", side_effect=mock_detail),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))
    assert len(filings) == 5
