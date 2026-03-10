import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.ne.scraper import (
    NebraskaScraper,
    _build_scraped_filing,
    _parse_date_ne,
    _parse_party_field,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ne"


@pytest.fixture
def search_acme():
    return json.loads((FIXTURES / "search_org_name_acme.json").read_text())


@pytest.fixture
def search_date_range():
    return json.loads((FIXTURES / "search_date_range.json").read_text())


@pytest.fixture
def search_single_day():
    return json.loads((FIXTURES / "search_single_day.json").read_text())


class TestParseDateNe:
    def test_standard_format(self):
        assert _parse_date_ne("06/26/2007") == date(2007, 6, 26)

    def test_leading_zeros(self):
        assert _parse_date_ne("01/01/2026") == date(2026, 1, 1)

    def test_none(self):
        assert _parse_date_ne(None) is None

    def test_empty(self):
        assert _parse_date_ne("") is None

    def test_whitespace(self):
        assert _parse_date_ne("   ") is None

    def test_bad_format(self):
        assert _parse_date_ne("not a date") is None


class TestParsePartyField:
    def test_org_with_city_state(self):
        name, city, state = _parse_party_field("ACME EQUIPMENT & RENTAL - MONROE, NE")
        assert name == "ACME EQUIPMENT & RENTAL"
        assert city == "MONROE"
        assert state == "NE"

    def test_long_name_with_city_state(self):
        name, city, state = _parse_party_field(
            "JOHN DEERE CONSTRUCTION & FORESTRY COMPANY - JOHNSTON, IA"
        )
        assert name == "JOHN DEERE CONSTRUCTION & FORESTRY COMPANY"
        assert city == "JOHNSTON"
        assert state == "IA"

    def test_empty(self):
        name, city, state = _parse_party_field("")
        assert name == ""
        assert city is None
        assert state is None

    def test_none(self):
        name, city, state = _parse_party_field(None)
        assert name == ""
        assert city is None
        assert state is None

    def test_name_only_no_location(self):
        name, city, state = _parse_party_field("SOME COMPANY")
        assert name == "SOME COMPANY"
        assert city is None
        assert state is None


class TestParseSearchResults:
    def test_parses_acme_results(self, search_acme):
        results = parse_search_results(search_acme)
        assert len(results) == 21

    def test_first_result_fields(self, search_acme):
        results = parse_search_results(search_acme)
        # Find the first result by SORT_INDEX (they're in dict order)
        first = results[0]
        assert first["filing_number"]
        assert first["record_type"]
        assert first["filing_date"]

    def test_has_debtor_info(self, search_acme):
        results = parse_search_results(search_acme)
        with_debtor = [r for r in results if r["debtor"]]
        assert len(with_debtor) > 0
        assert "ACME" in with_debtor[0]["debtor"]

    def test_has_secured_party(self, search_acme):
        results = parse_search_results(search_acme)
        with_sp = [r for r in results if r["secured_party"]]
        assert len(with_sp) > 0

    def test_amendment_present(self, search_acme):
        results = parse_search_results(search_acme)
        amendments = [r for r in results if r["record_type"] == "Amendment"]
        assert len(amendments) > 0

    def test_amendment_has_empty_debtor(self, search_date_range):
        results = parse_search_results(search_date_range)
        amendments = [r for r in results if r["record_type"] == "Amendment"]
        assert len(amendments) > 0
        empty_debtor_amendments = [a for a in amendments if not a["debtor"]]
        assert len(empty_debtor_amendments) > 0

    def test_date_range_results(self, search_date_range):
        results = parse_search_results(search_date_range)
        assert len(results) == 3

    def test_single_day_result(self, search_single_day):
        results = parse_search_results(search_single_day)
        assert len(results) == 1

    def test_empty_rows(self):
        results = parse_search_results({"template": [], "rows": {}})
        assert results == []

    def test_no_rows_key(self):
        results = parse_search_results({})
        assert results == []


class TestBuildScrapedFiling:
    def test_ucc_financing_statement(self):
        result = {
            "filing_number": "9807350274-1",
            "record_num": "9807350274-1",
            "id": 124544,
            "ucc_record_id": 47826,
            "debtor": "ACME EQUIPMENT & RENTAL - MONROE, NE",
            "record_type": "UCC Financing Statement",
            "secured_party": "THAYER COUNTY BANK - HEBRON, NE",
            "status": "Active",
            "filing_date": "06/26/2007",
            "lapse_date": "06/26/2027",
            "page_count": 1,
        }
        filing = _build_scraped_filing(result)
        assert filing.jurisdiction == "NE"
        assert filing.filing_number == "9807350274-1"
        assert filing.filing_type == "initial"
        assert filing.filing_category == "ucc"
        assert filing.filing_date == date(2007, 6, 26)
        assert filing.lapse_date == date(2027, 6, 26)
        assert filing.status == "active"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].name == "ACME EQUIPMENT & RENTAL"
        assert filing.debtors[0].address.city == "MONROE"
        assert filing.debtors[0].address.state == "NE"
        assert len(filing.secured_parties) == 1
        assert filing.secured_parties[0].name == "THAYER COUNTY BANK"
        assert filing.secured_parties[0].address.city == "HEBRON"

    def test_lapsed_status(self):
        result = {
            "filing_number": "9805246801-9",
            "record_num": "9805246801-9",
            "debtor": "ACME EQUIPMENT  AND  RENTAL - MONROE, NE",
            "record_type": "UCC Financing Statement",
            "secured_party": "THAYER COUNTY BANK - HEBRON, NE",
            "status": "Lapsed",
            "filing_date": "05/17/2005",
            "lapse_date": "05/17/2025",
        }
        filing = _build_scraped_filing(result)
        assert filing.status == "lapsed"

    def test_amendment_without_debtor(self):
        result = {
            "filing_number": "9726030625-9",
            "record_num": "9721256053-6",
            "debtor": "",
            "record_type": "Amendment",
            "secured_party": "",
            "status": "Active",
            "filing_date": "02/01/2026",
            "lapse_date": "03/02/2031",
        }
        filing = _build_scraped_filing(result)
        assert filing.filing_type == "amendment"
        assert filing.filing_category == "ucc"
        assert len(filing.debtors) == 0
        assert len(filing.secured_parties) == 0

    def test_state_tax_lien(self):
        result = {
            "filing_number": "2601027269-3",
            "record_num": "2601027269-3",
            "debtor": "ACME TRUCKING - NORFOLK, NE",
            "record_type": "Notice of State Tax Lien",
            "secured_party": "NEBRASKA DEPARTMENT OF REVENUE - LINCOLN, NE",
            "status": "Active",
            "filing_date": "01/27/2026",
            "lapse_date": "01/27/2036",
        }
        filing = _build_scraped_filing(result)
        assert filing.filing_type == "state_tax_lien"
        assert filing.filing_category == "state_tax_lien"


class TestNebraskaScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import get_scraper

        scraper = get_scraper("NE")
        assert scraper.jurisdiction == "NE"

    def test_attributes(self):
        scraper = NebraskaScraper()
        assert scraper.jurisdiction == "NE"
        assert scraper.data_source_type == "json_api"
        assert scraper.tier == 2
        assert scraper.supports_individual_debtors is False


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_acme):
    """Mock API to test deduplication and date iteration."""
    scraper = NebraskaScraper()

    call_count = {"search": 0}

    async def mock_search(session, *, start_date=None, end_date=None, org_name=""):
        call_count["search"] += 1
        if call_count["search"] == 1:
            return parse_search_results(search_acme)
        return []

    async def mock_processed_date(session):
        return date(2000, 1, 2)  # Only 2 days to iterate

    mock_session = AsyncMock()
    mock_session.verify = True
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_get_processed_through_date", side_effect=mock_processed_date),
        patch("openucc.scrapers.ne.scraper.tls_session", return_value=mock_session),
    ):
        filings = [f async for f in scraper.fetch_all()]

    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))
    assert len(filings) == 21


@pytest.mark.asyncio
async def test_search_subdivided_recurses_into_numeric_and_alpha_prefixes():
    scraper = NebraskaScraper()

    def _result(filing_number, debtor):
        return {
            "filing_number": filing_number,
            "record_num": filing_number,
            "debtor": debtor,
            "record_type": "UCC Financing Statement",
            "secured_party": "BANK - LINCOLN, NE",
            "status": "Active",
            "filing_date": "01/02/2026",
            "lapse_date": "01/02/2031",
        }

    capped_results = [_result(f"TOP{i}", "") for i in range(100)]
    responses = {
        "": capped_results,
        "A": [_result("A1", "ALPHA CO - OMAHA, NE")],
        "1": [_result("N1", "123 FARMS - NORFOLK, NE")],
    }

    async def mock_search(session, *, start_date=None, end_date=None, org_name=""):
        return responses.get(org_name, [])

    with patch.object(scraper, "_search", side_effect=mock_search):
        results = await scraper._search_subdivided(AsyncMock(), "2026-01-02")

    filing_numbers = {result["filing_number"] for result in results}
    assert "A1" in filing_numbers
    assert "N1" in filing_numbers


@pytest.mark.asyncio
async def test_search_subdivided_keeps_blank_debtor_rows():
    scraper = NebraskaScraper()

    capped_results = [
        {
            "filing_number": f"TOP{i}",
            "record_num": f"TOP{i}",
            "debtor": "",
            "record_type": "Amendment",
            "secured_party": "",
            "status": "Active",
            "filing_date": "01/02/2026",
            "lapse_date": "01/02/2031",
        }
        for i in range(100)
    ]

    async def mock_search(session, *, start_date=None, end_date=None, org_name=""):
        if org_name == "":
            return capped_results
        return []

    with patch.object(scraper, "_search", side_effect=mock_search):
        results = await scraper._search_subdivided(AsyncMock(), "2026-01-02")

    assert any(not result["debtor"] for result in results)
