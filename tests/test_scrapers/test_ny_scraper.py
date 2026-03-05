"""Tests for New York UCC scraper HTML parsing and field mapping."""

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from openucc.scrapers.ny.scraper import (
    NewYorkScraper,
    _build_scraped_filing,
    _parse_address_ny,
    _parse_date_ny,
    parse_search_results,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ny"


@pytest.fixture
def search_html():
    return (FIXTURES / "search_results.html").read_text()


@pytest.fixture
def empty_html():
    return (FIXTURES / "search_empty.html").read_text()


def test_parse_search_results(search_html):
    """Search results HTML should parse into filing group dicts."""
    groups = parse_search_results(search_html)

    assert len(groups) == 2

    # First group: TOKEN PRODUCTIONS / ACME COMPANY
    g1 = groups[0]
    assert len(g1["debtors"]) == 2
    assert g1["debtors"][0]["name"] == "TOKEN PRODUCTIONS, INC."
    assert g1["debtors"][1]["name"] == "THE ACME COMPANY, INC."
    assert len(g1["secured_parties"]) == 1
    assert g1["secured_parties"][0]["name"] == "SCREEN ACTORS GUILD, INC."
    assert len(g1["filings"]) == 2
    assert g1["filings"][0]["filing_number"] == "200411175965564"
    assert g1["filings"][0]["file_date"] == "11/17/2004"
    assert g1["filings"][0]["filing_type"] == "Financing Statement"
    assert g1["filings"][0]["image_url"] is not None
    assert "IMGVIEW.ASPX" in g1["filings"][0]["image_url"]
    assert g1["filings"][1]["filing_number"] == "200910085907509"
    assert g1["filings"][1]["filing_type"] == "Continuation"

    # Second group: LOUTZENHISER
    g2 = groups[1]
    assert len(g2["debtors"]) == 1
    assert g2["debtors"][0]["name"] == "LOUTZENHISER, CHRIS"
    assert "FREWSBURG" in g2["debtors"][0]["address_raw"]
    assert len(g2["secured_parties"]) == 1
    assert g2["secured_parties"][0]["name"] == "JAMESTOWN AREA COMMUNITY FCU"
    assert len(g2["filings"]) == 2
    assert g2["filings"][0]["filing_number"] == "202405238270100"


def test_parse_empty_results(empty_html):
    """No-results page should return empty list."""
    groups = parse_search_results(empty_html)
    assert groups == []


def test_parse_date_ny():
    """NY date parser should handle MM/DD/YYYY and edge cases."""
    assert _parse_date_ny("11/17/2004") == date(2004, 11, 17)
    assert _parse_date_ny("05/23/2024") == date(2024, 5, 23)
    assert _parse_date_ny("01/01/2025") == date(2025, 1, 1)
    assert _parse_date_ny("12/31/9999") is None  # Sentinel lapse date
    assert _parse_date_ny("") is None
    assert _parse_date_ny(None) is None
    assert _parse_date_ny("  ") is None
    assert _parse_date_ny("not-a-date") is None


def test_parse_address_ny_full():
    """Address with street, city, state, zip, country should parse correctly."""
    addr = _parse_address_ny("126 WATER ST, FREWSBURG, NY 14738, USA")
    assert addr.line1 == "126 WATER ST"
    assert addr.city == "FREWSBURG"
    assert addr.state == "NY"
    assert addr.zip == "14738"
    assert addr.country == "US"


def test_parse_address_ny_with_care_of():
    """Address with C/O prefix should preserve it in line1."""
    addr = _parse_address_ny("C/O WINICK & RICH, 919 THIRD AVENUE, NEW YORK, NY 10022, USA")
    assert addr.line1 == "C/O WINICK & RICH"
    assert addr.line2 == "919 THIRD AVENUE"
    assert addr.city == "NEW YORK"
    assert addr.state == "NY"
    assert addr.zip == "10022"


def test_parse_address_ny_no_zip():
    """Address without zip code should still parse state and city."""
    addr = _parse_address_ny("915 E SECOND ST, JAMESTOWN, NY, USA")
    assert addr.line1 == "915 E SECOND ST"
    assert addr.city == "JAMESTOWN"
    assert addr.state == "NY"
    assert addr.zip is None


def test_parse_address_ny_empty():
    """Empty or None address should return empty ScrapedAddress."""
    assert _parse_address_ny("") == _parse_address_ny(None)
    addr = _parse_address_ny("")
    assert addr.line1 is None
    assert addr.city is None


def test_build_scraped_filing(search_html):
    """Filing groups should convert to ScrapedFiling objects with correct fields."""
    groups = parse_search_results(search_html)
    filings = _build_scraped_filing(groups[0])

    assert len(filings) == 2

    # First filing: initial financing statement
    f1 = filings[0]
    assert f1.jurisdiction == "NY"
    assert f1.filing_number == "200411175965564"
    assert f1.filing_type == "initial"
    assert f1.filing_type_detail == "Financing Statement"
    assert f1.filing_category == "ucc"
    assert f1.filing_date == date(2004, 11, 17)
    assert f1.lapse_date == date(2009, 11, 17)
    assert f1.original_filing_number is None
    assert f1.image_url is not None
    assert len(f1.debtors) == 2
    assert f1.debtors[0].name == "TOKEN PRODUCTIONS, INC."
    assert f1.debtors[0].name_type == "organization"
    assert f1.debtors[0].address.city == "NEW YORK"
    assert f1.debtors[0].address.state == "NY"
    assert len(f1.secured_parties) == 1
    assert f1.secured_parties[0].name == "SCREEN ACTORS GUILD, INC."

    # Second filing: continuation (references original)
    f2 = filings[1]
    assert f2.filing_number == "200910085907509"
    assert f2.filing_type == "continuation"
    assert f2.original_filing_number == "200411175965564"


@pytest.mark.asyncio
async def test_fetch_all(search_html, empty_html):
    """fetch_all should yield deduplicated ScrapedFiling objects."""
    scraper = NewYorkScraper()

    call_count = 0

    async def mock_request(url, *, method="GET", data=None):
        nonlocal call_count
        call_count += 1
        if method == "POST" and data and data.get("p_name"):
            # Return results only for "A", empty for everything else
            if data["p_name"] == "A":
                return search_html
            return empty_html
        return empty_html

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        filings = [f async for f in scraper.fetch_all()]

    # 2 groups * 2 filings each = 4 filings from the "A" prefix
    assert len(filings) == 4
    filing_numbers = {f.filing_number for f in filings}
    assert "200411175965564" in filing_numbers
    assert "200910085907509" in filing_numbers
    assert "202405238270100" in filing_numbers
    assert "202407078350592" in filing_numbers


@pytest.mark.asyncio
async def test_deduplication(search_html, empty_html):
    """Same filing appearing in multiple prefix searches should not be duplicated."""
    scraper = NewYorkScraper()

    async def mock_request(url, *, method="GET", data=None):
        if method == "POST" and data and data.get("p_name"):
            # Return same results for all prefixes
            return search_html
        return empty_html

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        filings = [f async for f in scraper.fetch_all()]

    # Even though 26 prefixes all return same 4 filings,
    # dedup by filing_number should yield only 4 unique filings
    assert len(filings) == 4


@pytest.mark.asyncio
async def test_empty_results(empty_html):
    """No results from any prefix search should yield no filings."""
    scraper = NewYorkScraper()

    async def mock_request(url, *, method="GET", data=None):
        return empty_html

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        filings = [f async for f in scraper.fetch_all()]

    assert len(filings) == 0


@pytest.mark.asyncio
async def test_prefix_subdivision(search_html, empty_html):
    """When a prefix hits the result cap (10), it should be subdivided."""
    scraper = NewYorkScraper()

    subdivided_prefixes: list[str] = []

    async def mock_request(url, *, method="GET", data=None):
        if method == "POST" and data and data.get("p_name"):
            prefix = data["p_name"]
            subdivided_prefixes.append(prefix)
            if prefix == "A":
                # Return 10 groups to trigger subdivision (simulate with HTML)
                # We need to return HTML with >=10 filing groups
                return _make_multi_group_html(10)
            return empty_html
        return empty_html

    with patch.object(scraper, "_request", side_effect=mock_request), patch.object(
        scraper, "close", new_callable=AsyncMock
    ):
        _ = [f async for f in scraper.fetch_all()]

    # "A" should trigger subdivision into AA-AZ
    assert "A" in subdivided_prefixes
    assert "AA" in subdivided_prefixes
    assert "AZ" in subdivided_prefixes


def _make_multi_group_html(n: int) -> str:
    """Generate HTML with N filing groups for testing result cap detection."""
    groups_html = ""
    for i in range(n):
        fnum = f"20240101000{i:04d}"
        groups_html += f"""
        <table border="1" width="98%" align="CENTER"><tbody><tr><td>
        <table align="CENTER" width="100%">
        <tbody><tr>
        <td bgcolor="LIGHTGREY" align="left"><font size="-1">  {i + 1}.</font></td>
        <td bgcolor="LIGHTGREY" scope="row" width="60" align="left"><font size="-2"><b>Debtor Names:</b></font></td>
        <td bgcolor="LIGHTGREY" align="left"><font size="-1"><b>TEST DEBTOR {i}</b></font></td>
        <td bgcolor="LIGHTGREY" align="center"><font size="-1"><b>123 MAIN ST, NEW YORK, NY 10001, USA</b></font></td>
        </tr>
        <tr>
        <td bgcolor="FFF4D4"></td>
        <td bgcolor="FFF4D4" scope="row" width="60" align="left"><font size="-2"><b>Secured Party Names:</b></font></td>
        <td bgcolor="FFF4D4" align="left"><font size="-1"><b>TEST BANK {i}</b></font></td>
        <td bgcolor="FFF4D4" align="center"><font size="-1"><b>456 WALL ST, NEW YORK, NY 10005, USA</b></font></td>
        </tr>
        <tr><td></td><td></td></tr>
        </tbody></table>
        <table align="CENTER" width="100%">
        <tbody><tr>
        <th scope="col" bgcolor="#339999"><font size="-1">File no.</font></th>
        <th scope="col" bgcolor="#339999"><font size="-1">File Date</font></th>
        <th scope="col" bgcolor="#339999"><font size="-1">Lapse Date</font></th>
        <th scope="col" bgcolor="#339999"><font size="-1">Filing Type</font></th>
        <th scope="col" bgcolor="#339999"><font size="-1">Pages</font></th>
        <th scope="col" bgcolor="#339999"><font size="-1">Image</font></th>
        </tr>
        <tr>
        <td align="center" bgcolor="FFF4D4"><font size="-1"> {fnum}</font></td>
        <td align="center" bgcolor="FFF4D4"><font size="-1"> 01/01/2024</font></td>
        <td align="center" bgcolor="FFF4D4"><font size="-1"> 01/01/2029</font></td>
        <td align="center" bgcolor="FFF4D4"><font size="-1"> Financing Statement</font></td>
        <td align="center" bgcolor="FFF4D4"><font size="-1"> 1</font></td>
        <td align="center"><font size="-1"><a href="/IMG?id={{abc}}">View</a></font></td>
        </tr>
        </tbody></table>
        </td></tr></tbody></table>
        """
    return f"""<html><body>{groups_html}</body></html>"""
