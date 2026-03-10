"""Tests for the Florida commercial UCC bulk/API scraper."""

import csv
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from openucc.scrapers.fl.scraper import (
    ACTION_MAP,
    FloridaScraper,
    _build_filing,
    _build_history_entry,
    _build_party_from_bulk_row,
    _normalize_status,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "fl"


def _load_csv_rows(name: str) -> list[dict[str, str]]:
    with (FIXTURES / name).open(newline="", encoding="utf-8") as fixture:
        return list(csv.DictReader(fixture, delimiter="|"))


def _load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _zip_fixture(tmp_path: Path, fixture_name: str) -> Path:
    fixture_path = FIXTURES / fixture_name
    zip_path = tmp_path / f"{fixture_path.stem}.zip"
    with ZipFile(zip_path, "w") as archive:
        archive.write(fixture_path, arcname=fixture_path.name)
    return zip_path


def test_fl_builds_individual_and_organization_parties_from_bulk_rows():
    debtors = _load_csv_rows("sample_debtors.csv")
    secureds = _load_csv_rows("sample_secureds.csv")

    individual = _build_party_from_bulk_row(debtors[0], is_secured=False)
    organization = _build_party_from_bulk_row(debtors[2], is_secured=False)
    secured = _build_party_from_bulk_row(secureds[0], is_secured=True)

    assert individual is not None
    assert individual.name == "JACKSON MARTINE"
    assert individual.name_type == "individual"
    assert individual.organization_name is None
    assert individual.address.city == "PORT RICHEY"
    assert individual.address.country == "US"

    assert organization is not None
    assert organization.name == "CARGO WORLD LOGISTICS INC"
    assert organization.name_type == "organization"
    assert organization.organization_name == "CARGO WORLD LOGISTICS INC"

    assert secured is not None
    assert secured.name == "SOLAR MOSAIC LLC"
    assert secured.name_type == "organization"
    assert secured.address.country == "US"


def test_fl_builds_history_entries_from_events():
    events = _load_csv_rows("sample_events.csv")
    entry = _build_history_entry(events[0])

    assert entry.action_type == "change_entity"
    assert entry.action_filing_number == "202400008599"
    assert entry.description == "CHANGE ENTITY"
    assert entry.raw_data == events[0]


def test_fl_builds_initial_filing_records():
    filings = _load_csv_rows("sample_filings.csv")
    filing = _build_filing(filings[0])

    assert filing.jurisdiction == "FL"
    assert filing.filing_number == "202203592131"
    assert filing.filing_type == "initial"
    assert filing.filing_type_detail == "UCC1"
    assert filing.filing_category == "ucc"
    assert filing.status == "active"
    assert filing.source_url.endswith("filingNumber=202203592131&searchOptionType=DocumentNumber")
    assert set(filing.raw_data) == {"filing", "debtors", "secured_parties", "collateral", "history"}


@pytest.mark.asyncio
async def test_fl_streams_bulk_archives_into_scraped_filings(tmp_path):
    scraper = FloridaScraper()
    archive_paths = {
        "filings": _zip_fixture(tmp_path, "sample_filings.csv"),
        "debtors": _zip_fixture(tmp_path, "sample_debtors.csv"),
        "secured_parties": _zip_fixture(tmp_path, "sample_secureds.csv"),
        "events": _zip_fixture(tmp_path, "sample_events.csv"),
    }

    filings = [filing async for filing in scraper._stream_bulk_archives(archive_paths)]

    assert len(filings) == 2

    first = filings[0]
    assert first.filing_number == "202203592131"
    assert first.status == "active"
    assert len(first.debtors) == 2
    assert first.debtors[0].name_type == "individual"
    assert first.debtors[0].name == "JACKSON MARTINE"
    assert len(first.secured_parties) == 1
    assert first.secured_parties[0].name == "SOLAR MOSAIC LLC"
    assert len(first.history) == 1
    assert first.history[0].action_type == "change_entity"
    assert len(first.raw_data["debtors"]) == 2
    assert len(first.raw_data["secured_parties"]) == 1
    assert len(first.raw_data["history"]) == 1
    assert first.raw_data["collateral"] == []

    second = filings[1]
    assert second.filing_number == "202303441402"
    assert second.debtors[0].name_type == "organization"
    assert second.secured_parties[0].name == "AMPLUS 223 TRUST"
    assert second.history[0].action_filing_number == "202400000938"


@pytest.mark.asyncio
async def test_fl_stream_limit_stops_after_max_filings(tmp_path):
    scraper = FloridaScraper(max_filings=1)
    archive_paths = {
        "filings": _zip_fixture(tmp_path, "sample_filings.csv"),
        "debtors": _zip_fixture(tmp_path, "sample_debtors.csv"),
        "secured_parties": _zip_fixture(tmp_path, "sample_secureds.csv"),
        "events": _zip_fixture(tmp_path, "sample_events.csv"),
    }

    filings = [filing async for filing in scraper._stream_bulk_archives(archive_paths)]

    assert len(filings) == 1
    assert filings[0].filing_number == "202203592131"


def test_fl_public_detail_fixture_matches_expected_contract():
    detail = _load_json("detail_202503376981.json")
    payload = detail["payload"]

    assert payload["uccNumber"] == "202503376981"
    assert payload["documentType"] == "UCC1"
    assert payload["fileImageExists"] is True
    assert payload["securedPartiesTotalCount"] == 1
    assert payload["debtorPartiesTotalCount"] == 2


def test_fl_search_types_fixture_includes_org_and_individual_modes():
    payload = _load_json("search_types.json")["payload"]
    ids = {item["id"] for item in payload}

    assert "OrganizationDebtorName" in ids
    assert "IndividualDebtorName" in ids
    assert "DocumentNumber" in ids


def test_fl_action_map_and_status_normalization():
    assert ACTION_MAP["CHA"] == "change_entity"
    assert ACTION_MAP["DE"] == "delete_entity"
    assert ACTION_MAP["T"] == "termination"
    assert _normalize_status("Filed") == "active"
    assert _normalize_status("Lapsed") == "lapsed"
    assert _normalize_status("Terminated") == "terminated"
