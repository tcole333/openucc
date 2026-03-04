"""Tests for Florida FLR scraper fixed-width parsing and field mapping."""
from datetime import date
from pathlib import Path

import pytest

from openucc.scrapers.fl.scraper import (
    ACTION_MAP,
    DEBTOR_FIELDS,
    EVENT_FIELDS,
    FILING_FIELDS,
    SECURED_FIELDS,
    STATUS_MAP,
    TYPE_MAP,
    FloridaScraper,
    _build_party,
    _parse_date_mmddyyyy,
    _parse_line,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "fl"


@pytest.mark.asyncio
async def test_fl_parses_fixed_width_filings():
    """82-char filing lines should be parsed into ScrapedFiling objects."""
    scraper = FloridaScraper()
    filings: dict = {}
    scraper._parse_filings_file(FIXTURES / "sample_filings.txt", filings)

    assert len(filings) == 3

    # First filing: active federal lien
    f1 = filings["26FLR0000270"]
    assert f1.jurisdiction == "FL"
    assert f1.filing_number == "26FLR0000270"
    assert f1.status == "active"
    assert f1.filing_type == "federal_lien"
    assert f1.filing_category == "irs_lien"
    assert f1.filing_date == date(2025, 1, 15)
    assert f1.lapse_date == date(2025, 1, 15)

    # Second filing: terminated UCC lien
    f2 = filings["25FLR0000310"]
    assert f2.status == "terminated"
    assert f2.filing_type == "ucc_lien"
    assert f2.filing_category == "ucc"
    assert f2.filing_date == date(2024, 3, 20)

    # Third filing: lapsed federal lien
    f3 = filings["24FLR0000990"]
    assert f3.status == "lapsed"
    assert f3.filing_type == "federal_lien"


@pytest.mark.asyncio
async def test_fl_parses_debtors_and_secured():
    """206-char debtor/secured lines should be parsed with name and address."""
    scraper = FloridaScraper()
    filings: dict = {}

    # Parse filings first, then debtors and secured
    scraper._parse_filings_file(FIXTURES / "sample_filings.txt", filings)
    scraper._parse_party_file(FIXTURES / "sample_debtors.txt", filings, is_secured=False)
    scraper._parse_party_file(FIXTURES / "sample_secured.txt", filings, is_secured=True)

    f1 = filings["26FLR0000270"]
    assert len(f1.debtors) == 1
    assert f1.debtors[0].name == "SMITH JOHN ROBERT"
    assert f1.debtors[0].name_type == "individual"
    assert f1.debtors[0].address.line1 == "123 MAIN ST"
    assert f1.debtors[0].address.line2 == "APT 4B"
    assert f1.debtors[0].address.city == "MIAMI"
    assert f1.debtors[0].address.state == "FL"

    assert len(f1.secured_parties) == 1
    assert f1.secured_parties[0].name == "INTERNAL REVENUE SERVICE"
    assert f1.secured_parties[0].name_type == "organization"
    assert f1.secured_parties[0].organization_name == "INTERNAL REVENUE SERVICE"
    assert f1.secured_parties[0].address.city == "WASHINGTON"
    assert f1.secured_parties[0].address.state == "DC"


@pytest.mark.asyncio
async def test_fl_events_become_history():
    """Events file should be parsed into ScrapedHistoryEntry objects on the right filing."""
    scraper = FloridaScraper()
    filings: dict = {}
    scraper._parse_filings_file(FIXTURES / "sample_filings.txt", filings)
    scraper._parse_events_file(FIXTURES / "sample_events.txt", filings)

    # Two events apply to 26FLR0000270
    f1 = filings["26FLR0000270"]
    assert len(f1.history) == 2
    assert f1.history[0].action_type == "certificate_of_release"
    assert f1.history[0].action_date == date(2026, 1, 1)
    assert f1.history[0].action_filing_number == "27FLR0000101"
    assert f1.history[0].description == "AMENDMENT TO CORRECT DEBTOR NAME"

    assert f1.history[1].action_type == "termination"
    assert f1.history[1].action_date == date(2026, 3, 1)

    # One event applies to 25FLR0000310
    f2 = filings["25FLR0000310"]
    assert len(f2.history) == 1
    assert f2.history[0].action_type == "amendment"


@pytest.mark.asyncio
async def test_fl_status_and_type_mapping():
    """Status codes A/T/L and type codes U/F should be normalized."""
    assert STATUS_MAP["A"] == "active"
    assert STATUS_MAP["T"] == "terminated"
    assert STATUS_MAP["L"] == "lapsed"
    assert TYPE_MAP["U"] == "ucc_lien"
    assert TYPE_MAP["F"] == "federal_lien"

    # Verify in parsed filings
    scraper = FloridaScraper()
    filings: dict = {}
    scraper._parse_filings_file(FIXTURES / "sample_filings.txt", filings)

    statuses = {f.filing_number: f.status for f in filings.values()}
    assert statuses["26FLR0000270"] == "active"
    assert statuses["25FLR0000310"] == "terminated"
    assert statuses["24FLR0000990"] == "lapsed"


@pytest.mark.asyncio
async def test_fl_individual_vs_corporate_name():
    """P=individual and C=organization name_format should map correctly."""
    individual_rec = {
        "name": "DOE JANE MARIE",
        "name_format": "P",
        "address1": "100 OAK AVE",
        "address2": None,
        "city": "TAMPA",
        "state": "FL",
        "zip_code": "33601",
        "country": "US",
    }
    corp_rec = {
        "name": "ACME CORPORATION",
        "name_format": "C",
        "address1": "500 CORP PKWY",
        "address2": "STE 200",
        "city": "ORLANDO",
        "state": "FL",
        "zip_code": "32801",
        "country": "US",
    }

    individual = _build_party(individual_rec)
    assert individual is not None
    assert individual.name_type == "individual"
    assert individual.organization_name is None

    corp = _build_party(corp_rec)
    assert corp is not None
    assert corp.name_type == "organization"
    assert corp.organization_name == "ACME CORPORATION"


def test_fl_parse_date_mmddyyyy():
    """MMDDYYYY date parsing edge cases."""
    assert _parse_date_mmddyyyy("01152025") == date(2025, 1, 15)
    assert _parse_date_mmddyyyy("12312024") == date(2024, 12, 31)
    assert _parse_date_mmddyyyy("00000000") is None
    assert _parse_date_mmddyyyy("") is None
    assert _parse_date_mmddyyyy(None) is None
    assert _parse_date_mmddyyyy("  ") is None
    # 9999 year = no expiration
    assert _parse_date_mmddyyyy("12319999") is None


def test_fl_parse_line_handles_short_lines():
    """Fixed-width parser should handle lines shorter than expected."""
    short_line = "26FLR000027001152025"
    rec = _parse_line(short_line, FILING_FIELDS)
    assert rec["doc_number"] == "26FLR0000270"
    assert rec["filing_date"] == "01152025"
    # Fields beyond line length should be None
    assert rec["filing_status"] is None
    assert rec["cur_sec_ctr"] is None


def test_fl_action_map_coverage():
    """All expected action codes should be mapped."""
    expected = {"COR", "COD", "A", "C", "T", "R", "BAN", "PR", "SUB", "ASG"}
    assert set(ACTION_MAP.keys()) == expected
