import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from openucc.scrapers.wi.scraper import (
    WisconsinRequestError,
    WisconsinScraper,
    _build_scraped_filing,
    _parse_address,
    _parse_date_wi,
    parse_detail,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "wi"


@pytest.fixture
def search_toyota():
    return json.loads((FIXTURES / "search_results_toyota_contains.json").read_text())


@pytest.fixture
def search_smith_page1():
    return json.loads((FIXTURES / "search_results_smith_page1.json").read_text())


@pytest.fixture
def search_individual_john_smith():
    return json.loads((FIXTURES / "search_results_individual_smith_john.json").read_text())


@pytest.fixture
def search_empty():
    return json.loads((FIXTURES / "search_results_empty.json").read_text())


@pytest.fixture
def detail_lien():
    return json.loads(
        (FIXTURES / "detail_by_lien_20200116000188-5.json").read_text()
    )


@pytest.fixture
def filing_history():
    return json.loads(
        (FIXTURES / "filing_history_20200116000188-5.json").read_text()
    )


class TestParseDateWi:
    def test_search_format(self):
        assert _parse_date_wi("01/16/2020 10:25") == date(2020, 1, 16)

    def test_search_format_date_only(self):
        assert _parse_date_wi("01/16/2030") == date(2030, 1, 16)

    def test_iso_format(self):
        assert _parse_date_wi("2020-01-16T10:25:49.897") == date(2020, 1, 16)

    def test_none(self):
        assert _parse_date_wi(None) is None

    def test_empty(self):
        assert _parse_date_wi("") is None

    def test_whitespace(self):
        assert _parse_date_wi("   ") is None

    def test_bad_format(self):
        assert _parse_date_wi("not a date") is None


class TestParseAddress:
    def test_full_address(self):
        result = _parse_address("9555 S Chicago Rd, Oak Creek, WI, 53154, USA")
        assert result["street"] == "9555 S Chicago Rd"
        assert result["city"] == "Oak Creek"
        assert result["state"] == "WI"
        assert result["zip"] == "53154"

    def test_none_address(self):
        assert _parse_address("NONE") == {}

    def test_empty_address(self):
        assert _parse_address("") == {}

    def test_null(self):
        assert _parse_address(None) == {}

    def test_city_state_zip_only(self):
        result = _parse_address("Eau Galle, WI, 54737, USA")
        assert "street" not in result
        assert result["city"] == "Eau Galle"
        assert result["state"] == "WI"
        assert result["zip"] == "54737"

    def test_multiline_address_uses_tail_for_city_state_zip(self):
        result = _parse_address(
            "C/O DAVID WEISS, GENERAL CAPITAL MANAGEMENT INC., "
            "6938 NORTH SANTA MONICA BLVD, FOX POINT, WI, 53217, USA"
        )
        assert result["street"] == "6938 NORTH SANTA MONICA BLVD"
        assert result["line2"] == "C/O DAVID WEISS, GENERAL CAPITAL MANAGEMENT INC."
        assert result["city"] == "FOX POINT"
        assert result["state"] == "WI"
        assert result["zip"] == "53217"


class TestParseSearchResults:
    def test_parses_results(self, search_toyota):
        results = parse_search_results(search_toyota)
        assert len(results) == 10

    def test_first_result(self, search_toyota):
        results = parse_search_results(search_toyota)
        first = results[0]
        assert first["lien_number"] == "20200116000188-5"
        assert first["filing_type"] == "UCC1 Initial Financing Statement"
        assert first["debtor_name"] == "Crystal Lake Toyota Scion LLC"
        assert first["secured_party_name"] == "NEXTGEAR CAPITAL, INC."
        assert first["lien_status"] == "Active"

    def test_has_lapse_date(self, search_toyota):
        results = parse_search_results(search_toyota)
        with_lapse = [r for r in results if r["lapse_date"]]
        assert len(with_lapse) > 0

    def test_duplicate_lien_numbers(self, search_toyota):
        """API returns one row per debtor name variant — duplicates expected."""
        results = parse_search_results(search_toyota)
        lien_numbers = [r["lien_number"] for r in results]
        # Some lien numbers should appear multiple times
        assert len(lien_numbers) > len(set(lien_numbers))

    def test_no_results(self, search_empty):
        results = parse_search_results(search_empty)
        assert results == []

    def test_pagination_info(self, search_smith_page1):
        outer = search_smith_page1["data"]
        assert outer["totalPages"] == 19
        assert outer["totalCount"] == 186
        assert outer["hasNextPage"] is True

    def test_individual_mode_fixture_is_live(self, search_individual_john_smith):
        results = parse_search_results(search_individual_john_smith)
        assert len(results) > 0
        assert results[0]["debtor_name"] == "JOHN G SMITH"
        assert results[0]["secured_party_name"] == "DEERE & COMPANY"


class TestParseDetail:
    def test_detail_fields(self, detail_lien):
        detail = parse_detail(detail_lien)
        assert detail is not None
        assert detail["lien_number"] == "20200116000188-5"
        assert detail["filing_type"] == "UCC1 Initial Financing Statement"
        assert detail["debtor_name"] == "Lake View Motors LLC"
        assert detail["debtor_type"] == "Organization"
        assert detail["lien_status"] == "Active"

    def test_detail_address(self, detail_lien):
        detail = parse_detail(detail_lien)
        assert detail["debtor_address"] == "9555 S Chicago Rd, Oak Creek, WI, 53154, USA"

    def test_detail_dates(self, detail_lien):
        detail = parse_detail(detail_lien)
        # ISO format dates
        assert "2020-01-16" in detail["filing_date"]
        assert "2030-01-16" in detail["lapse_date"]

    def test_empty_response(self, search_empty):
        # search_empty has succeeded=true but empty data
        detail = parse_detail(search_empty)
        assert detail is None


class TestBuildScrapedFiling:
    def test_from_search_only(self):
        search_info = {
            "lien_number": "20200116000188-5",
            "lien_guid": "33888c2a-865d-4ca1-9bdf-597159c4aa0a",
            "id_lien": 300984,
            "filing_type": "UCC1 Initial Financing Statement",
            "filing_date": "01/16/2020 10:25",
            "lapse_date": "01/16/2030",
            "lien_status": "Active",
            "debtor_name": "Crystal Lake Toyota Scion LLC",
            "debtor_type": "Organization",
            "city": "Oak Creek",
            "state": "Wisconsin",
            "secured_party_name": "NEXTGEAR CAPITAL, INC.",
            "secured_party_type": "Organization",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.jurisdiction == "WI"
        assert filing.filing_number == "20200116000188-5"
        assert filing.filing_type == "initial"
        assert filing.filing_category == "ucc"
        assert filing.filing_date == date(2020, 1, 16)
        assert filing.lapse_date == date(2030, 1, 16)
        assert filing.status == "active"
        assert len(filing.debtors) == 1
        assert filing.debtors[0].name == "Crystal Lake Toyota Scion LLC"
        assert filing.debtors[0].address.city == "Oak Creek"
        assert filing.debtors[0].address.state == "WI"
        assert len(filing.secured_parties) == 1
        assert filing.secured_parties[0].name == "NEXTGEAR CAPITAL, INC."
        assert set(filing.raw_data) == {
            "filing",
            "debtors",
            "secured_parties",
            "collateral",
            "history",
        }

    def test_with_detail(self, detail_lien):
        search_info = {
            "lien_number": "20200116000188-5",
            "lien_guid": "33888c2a-865d-4ca1-9bdf-597159c4aa0a",
            "id_lien": 300984,
            "filing_type": "UCC1 Initial Financing Statement",
            "filing_date": "01/16/2020 10:25",
            "lapse_date": "01/16/2030",
            "lien_status": "Active",
            "debtor_name": "Crystal Lake Toyota Scion LLC",
            "debtor_type": "Organization",
            "city": "Oak Creek",
            "state": "Wisconsin",
            "secured_party_name": "NEXTGEAR CAPITAL, INC.",
            "secured_party_type": "Organization",
        }
        detail = parse_detail(detail_lien)
        filing = _build_scraped_filing(search_info, detail)
        # Detail overrides debtor name
        assert filing.debtors[0].name == "Lake View Motors LLC"
        # Detail provides full address
        assert filing.debtors[0].address.line1 == "9555 S Chicago Rd"
        assert filing.debtors[0].address.city == "Oak Creek"
        assert filing.debtors[0].address.state == "WI"
        assert filing.debtors[0].address.zip == "53154"
        assert filing.raw_data["filing"]["detail"] == detail

    def test_with_multiline_detail_address(self):
        search_info = {
            "lien_number": "20200116000188-5",
            "filing_type": "UCC1 Initial Financing Statement",
            "filing_date": "01/16/2020 10:25",
            "lapse_date": "01/16/2030",
            "lien_status": "Active",
            "debtor_name": "Crystal Lake Toyota Scion LLC",
            "debtor_type": "Organization",
            "secured_party_name": "NEXTGEAR CAPITAL, INC.",
            "secured_party_type": "Organization",
        }
        detail = {
            "lien_number": "20200116000188-5",
            "filing_type": "UCC1 Initial Financing Statement",
            "filing_date": "2020-01-16T10:25:49.897",
            "lapse_date": "2030-01-16T00:00:00",
            "termination_date": None,
            "lien_status": "Active",
            "debtor_name": "85 OCONOMOWOC, LLC",
            "debtor_type": "Organization",
            "debtor_address": (
                "C/O DAVID WEISS, GENERAL CAPITAL MANAGEMENT INC., "
                "6938 NORTH SANTA MONICA BLVD, FOX POINT, WI, 53217, USA"
            ),
        }

        filing = _build_scraped_filing(search_info, detail)

        assert filing.debtors[0].address.line1 == "6938 NORTH SANTA MONICA BLVD"
        assert filing.debtors[0].address.line2 == "C/O DAVID WEISS, GENERAL CAPITAL MANAGEMENT INC."
        assert filing.debtors[0].address.city == "FOX POINT"
        assert filing.debtors[0].address.state == "WI"
        assert filing.debtors[0].address.zip == "53217"

    def test_individual_search_mode_uses_detail_type(self, search_individual_john_smith):
        search_info = parse_search_results(search_individual_john_smith)[0]
        detail = {
            "lien_number": search_info["lien_number"],
            "filing_type": search_info["filing_type"],
            "filing_date": search_info["filing_date"],
            "lapse_date": search_info["lapse_date"],
            "termination_date": None,
            "lien_status": search_info["lien_status"],
            "debtor_name": search_info["debtor_name"],
            "debtor_type": "Individual",
            "debtor_address": "Eau Galle, WI, 54737, USA",
        }
        filing = _build_scraped_filing(
            search_info,
            detail,
            debtor_search_mode="individual",
        )

        assert filing.debtors[0].name == "JOHN G SMITH"
        assert filing.debtors[0].name_type == "individual"
        assert filing.debtors[0].organization_name is None

    def test_lapsed_status(self):
        search_info = {
            "lien_number": "123",
            "filing_type": "UCC1 Initial Financing Statement",
            "filing_date": "01/01/2020 08:00",
            "lapse_date": "01/01/2025",
            "lien_status": "Lapsed",
            "debtor_name": "TEST CO",
            "debtor_type": "Organization",
            "secured_party_name": "BANK",
            "secured_party_type": "Organization",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.status == "lapsed"

    def test_amendment_filing_type(self):
        search_info = {
            "lien_number": "456",
            "filing_type": "UCC3 Amendment - Secured Party Change",
            "filing_date": "06/15/2023 12:00",
            "lapse_date": "",
            "lien_status": "Active",
            "debtor_name": "ACME LLC",
            "debtor_type": "Organization",
            "secured_party_name": "NEW BANK",
            "secured_party_type": "Organization",
        }
        filing = _build_scraped_filing(search_info)
        assert filing.filing_type == "amendment"
        assert filing.filing_category == "ucc"


class TestWisconsinScraperRegistration:
    def test_registered(self):
        from openucc.scrapers.registry import list_scrapers

        scrapers = list_scrapers()
        assert "WI" in scrapers

    def test_jurisdiction(self):
        scraper = WisconsinScraper()
        assert scraper.jurisdiction == "WI"
        assert scraper.data_source_type == "json_api"
        assert scraper.tier == 2


@pytest.mark.asyncio
async def test_fetch_all_deduplicates(search_toyota, detail_lien):
    """Mock JSON API to test deduplication across overlapping prefix results."""
    scraper = WisconsinScraper()

    results = parse_search_results(search_toyota)
    # Dedup results to get unique lien numbers (simulating what fetch_all does)
    unique_results = []
    seen_lien = set()
    for r in results:
        if r["lien_number"] not in seen_lien:
            seen_lien.add(r["lien_number"])
            unique_results.append(r)

    async def mock_search(prefix, *, page=1, individual=False):
        if prefix in ("Y", "Z") and page == 1 and not individual:
            return list(results), len(results)  # Return all including dupes
        return [], 0

    async def mock_detail(lien_number):
        return parse_detail(detail_lien)

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_get_detail", side_effect=mock_detail),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    filing_numbers = [f.filing_number for f in filings]
    # All filing numbers should be unique (dedup works)
    assert len(filing_numbers) == len(set(filing_numbers))
    # Both prefixes return same results, so total should equal unique count
    assert len(filings) == len(unique_results)


@pytest.mark.asyncio
async def test_fetch_all_deduplicates_across_org_and_individual_modes(
    search_toyota,
    search_individual_john_smith,
    detail_lien,
):
    scraper = WisconsinScraper()

    org_results = parse_search_results(search_toyota)
    individual_results = parse_search_results(search_individual_john_smith)
    overlapping = dict(individual_results[0])
    overlapping["lien_number"] = org_results[0]["lien_number"]

    async def mock_search(prefix, *, page=1, individual=False):
        if prefix == "C" and not individual and page == 1:
            return org_results, len(org_results)
        if prefix == "J" and individual and page == 1:
            return [overlapping], 1
        return [], 0

    async def mock_iter_queries():
        yield ("C", False)
        yield ("J", True)

    async def mock_detail(_lien_number):
        return parse_detail(detail_lien)

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_iter_prefix_queries", side_effect=mock_iter_queries),
        patch.object(scraper, "_get_detail", side_effect=mock_detail),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    filing_numbers = [f.filing_number for f in filings]
    assert len(filing_numbers) == len(set(filing_numbers))


@pytest.mark.asyncio
async def test_fetch_all_respects_max_filings(search_toyota, detail_lien):
    scraper = WisconsinScraper(max_filings=1)

    async def mock_search(prefix, *, page=1, individual=False):
        if prefix == "C" and not individual and page == 1:
            return parse_search_results(search_toyota), 10
        return [], 0

    async def mock_iter_queries():
        yield ("C", False)

    mock_detail = AsyncMock(return_value=parse_detail(detail_lien))

    with (
        patch.object(scraper, "_search", side_effect=mock_search),
        patch.object(scraper, "_iter_prefix_queries", side_effect=mock_iter_queries),
        patch.object(scraper, "_get_detail", mock_detail),
        patch.object(scraper, "close"),
    ):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 1
    assert mock_detail.await_count == 1


@pytest.mark.asyncio
async def test_iter_prefix_queries_subdivides_large_org_and_individual_prefixes():
    scraper = WisconsinScraper()

    counts = {
        ("S", False): 6000,
        ("S", True): 6000,
        ("SA", False): 12,
        ("SA", True): 9,
    }

    async def mock_search(prefix, *, page=1, individual=False):
        return [], counts.get((prefix, individual), 0)

    with patch.object(scraper, "_search", side_effect=mock_search):
        seen = []
        async for prefix, individual in scraper._iter_prefix_queries():
            if prefix.startswith("SA"):
                seen.append((prefix, individual))
            if len(seen) >= 2:
                break

    assert ("SA", False) in seen
    assert ("SA", True) in seen


@pytest.mark.asyncio
async def test_search_retries_malformed_null_envelope(search_toyota):
    scraper = WisconsinScraper()
    responses = [
        {"data": None, "succeeded": True},
        search_toyota,
    ]

    with (
        patch.object(scraper, "_request_json", AsyncMock(side_effect=responses)),
        patch("openucc.scrapers.wi.scraper.asyncio.sleep", AsyncMock()),
    ):
        results, total_count = await scraper._search("C")

    assert total_count == 10
    assert len(results) == 10


def test_parse_search_results_handles_null_envelope():
    assert parse_search_results({"data": None, "succeeded": True}) == []


@pytest.mark.asyncio
async def test_search_raises_when_request_failure_exhausts_retries():
    scraper = WisconsinScraper()

    with (
        patch.object(
            scraper,
            "_request_json",
            AsyncMock(side_effect=WisconsinRequestError("search blocked")),
        ),
        pytest.raises(WisconsinRequestError, match="search blocked"),
    ):
        await scraper._search("A")


@pytest.mark.asyncio
async def test_request_json_retries_403_and_slows_interval(search_toyota):
    scraper = WisconsinScraper()
    request = httpx.Request("POST", "https://example.test/search")
    response_403 = httpx.Response(403, request=request)
    success_response = Mock()
    success_response.raise_for_status = Mock()
    success_response.json = Mock(return_value=search_toyota)

    client = Mock()
    client.request = AsyncMock(
        side_effect=[
            httpx.HTTPStatusError("forbidden", request=request, response=response_403),
            success_response,
        ]
    )

    with (
        patch.object(scraper, "_get_client", AsyncMock(return_value=client)),
        patch("openucc.scrapers.wi.scraper.rate_limiter.acquire", AsyncMock()),
        patch("openucc.scrapers.wi.scraper.asyncio.sleep", AsyncMock()),
    ):
        result = await scraper._request_json("POST", "https://example.test/search", required=True, json={})

    assert result == search_toyota
    assert scraper._request_interval > scraper.request_rate_limit_seconds
