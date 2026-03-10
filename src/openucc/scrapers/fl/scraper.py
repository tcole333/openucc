"""Florida commercial UCC scraper — production public API + bulk CSV downloads.

Production source:
  Web:       https://floridaucc.com
  Public API https://publicsearchapi.floridaucc.com

Canonical ingestion path:
  Full bulk downloads for Filings, Debtors, Secureds, and Events.

Notes:
  - The public API exposes current commercial Article 9 UCC data.
  - Structured collateral text is not exposed on the public bulk/API surface.
  - Authenticated online APIs expose collateral-bearing fields, but those endpoints
    are not publicly readable and are intentionally not a dependency here.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedHistoryEntry,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

PORTAL_URL = "https://floridaucc.com"
PUBLIC_API_BASE = "https://publicsearchapi.floridaucc.com"
DOWNLOADS_URL = f"{PUBLIC_API_BASE}/Downloads"
DETAIL_URL = f"{PUBLIC_API_BASE}/filing-details"
SEARCH_TYPES_URL = f"{PUBLIC_API_BASE}/search-types"
SEARCH_URL = f"{PUBLIC_API_BASE}/Search"

BULK_FILE_TYPES = {
    "filings": "Filings",
    "debtors": "Debtors",
    "secured_parties": "Secureds",
    "events": "Events",
}

STATUS_MAP = {
    "filed": "active",
    "lapsed": "lapsed",
    "terminated": "terminated",
    "cancelled": "terminated",
}

ACTION_MAP = {
    "A": "amendment",
    "AD": "add_entity",
    "ASG": "assignment",
    "BAN": "bankruptcy",
    "C": "continuation",
    "CHA": "change_entity",
    "COD": "certificate_of_discharge",
    "COR": "certificate_of_release",
    "DE": "delete_entity",
    "PR": "partial_release",
    "R": "release",
    "SUB": "subordination",
    "T": "termination",
}


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(cleaned[:10], fmt).date()
            if parsed.year >= 9999:
                return None
            return parsed
        except ValueError:
            continue
    return None


def _normalize_status(value: str | None) -> str:
    if not value:
        return "active"
    normalized = STATUS_MAP.get(value.strip().lower())
    return normalized or value.strip().lower()


def _strip(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _normalize_country(value: str | None) -> str:
    cleaned = _strip(value)
    if not cleaned:
        return "US"
    if cleaned.lower() in {"us", "usa", "united states", "united states of america"}:
        return "US"
    return cleaned[:5]


def _name_type_from_code(value: str | None) -> str:
    return "individual" if (value or "").strip().upper() == "P" else "organization"


def _build_party_from_bulk_row(row: dict[str, str], *, is_secured: bool) -> ScrapedParty | None:
    prefix = "Sec" if is_secured else "Deb"
    name = _strip(row.get(f"{prefix}Name"))
    if not name:
        return None

    name_type = _name_type_from_code(row.get(f"{prefix}NameFormat"))
    return ScrapedParty(
        name=name,
        name_type=name_type,
        organization_name=name if name_type == "organization" else None,
        address=ScrapedAddress(
            line1=_strip(row.get(f"{prefix}AddressLine1")),
            line2=_strip(row.get(f"{prefix}AddressLine2")),
            city=_strip(row.get(f"{prefix}City")),
            state=_strip(row.get(f"{prefix}State")) or _strip(row.get(f"{prefix}StateProvince")),
            zip=_strip(row.get(f"{prefix}ZipCode")),
            country=_normalize_country(row.get(f"{prefix}Country")),
        ),
        record_status=_normalize_status(row.get(f"{prefix}FilingStatus")),
        source_id=_strip(row.get(f"{prefix}RefNumber")),
    )


def _build_history_entry(row: dict[str, str]) -> ScrapedHistoryEntry:
    action_code = _strip(row.get("ActionCode"))
    return ScrapedHistoryEntry(
        action_type=ACTION_MAP.get(action_code or "", action_code.lower() if action_code else None),
        action_date=_parse_date(row.get("EventDate")),
        action_filing_number=_strip(row.get("Ucc3FilingNumber")),
        description=_strip(row.get("ActionVerbage")),
        raw_data=row,
    )


def _build_filing(row: dict[str, str]) -> ScrapedFiling:
    filing_number = row["Ucc1FilingNumber"].strip()
    return ScrapedFiling(
        jurisdiction="FL",
        filing_number=filing_number,
        filing_type="initial",
        filing_type_detail="UCC1",
        filing_category="ucc",
        filing_date=_parse_date(row.get("FilingDate")),
        lapse_date=_parse_date(row.get("FilingExpDate")),
        status=_normalize_status(row.get("FilingStatus")),
        source_url=f"{DETAIL_URL}?filingNumber={filing_number}&searchOptionType=DocumentNumber",
        raw_data={
            "filing": row,
            "debtors": [],
            "secured_parties": [],
            "collateral": [],
            "history": [],
        },
    )


def _iter_zip_csv_rows(zip_path: Path) -> Iterator[dict[str, str]]:
    with zipfile.ZipFile(zip_path) as archive:
        members = [name for name in archive.namelist() if not name.endswith("/")]
        if len(members) != 1:
            raise ValueError(f"Expected one CSV in {zip_path.name}, found {members}")

        with archive.open(members[0]) as raw_file:
            text_file = io.TextIOWrapper(raw_file, encoding="utf-8-sig", errors="replace", newline="")
            reader = csv.DictReader(text_file, delimiter="|")
            for row in reader:
                normalized = {key: value for key, value in row.items() if key is not None}
                if any(_strip(value) for value in normalized.values()):
                    yield normalized


def _iter_grouped_zip_csv_rows(zip_path: Path, key_field: str) -> Iterator[tuple[str, list[dict[str, str]]]]:
    rows = _iter_zip_csv_rows(zip_path)
    for key, group in groupby(rows, key=lambda row: (row.get(key_field) or "").strip()):
        if not key:
            continue
        yield key, list(group)


@dataclass
class _GroupedRowCursor:
    iterator: Iterator[tuple[str, list[dict[str, str]]]]
    current: tuple[str, list[dict[str, str]]] | None = None

    def __post_init__(self) -> None:
        self.current = next(self.iterator, None)

    def take(self, key: str) -> list[dict[str, str]]:
        while self.current and self.current[0] < key:
            self.current = next(self.iterator, None)
        if self.current and self.current[0] == key:
            rows = self.current[1]
            self.current = next(self.iterator, None)
            return rows
        return []


@register_scraper
class FloridaScraper(BaseScraper):
    """Florida commercial UCC scraper using the public bulk/API source."""

    jurisdiction = "FL"
    tier = 1
    batch_commit_size = 1000
    data_source_type = "http_bulk"
    portal_url = PORTAL_URL
    has_collateral = False
    has_images = True
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = (
        "Production public bulk/API exposes filings, debtors, secured parties, events, and images, "
        "but not structured collateral text; collateral would require authenticated API access or OCR of public images."
    )
    supports_incremental = False
    supports_individual_debtors = True
    enumeration_strategy = "bulk"
    validation_level = "live_parser"
    rate_limit_seconds = 0.0

    def __init__(self, *, max_filings: int | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self.max_filings = max_filings

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=120.0, follow_redirects=True)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        with tempfile.TemporaryDirectory() as tmpdir:
            download_dir = Path(tmpdir)
            archive_paths = await self._download_full_archives(download_dir)
            try:
                async for filing in self._stream_bulk_archives(archive_paths):
                    yield filing
            finally:
                await self.close()

    async def health_check(self) -> bool:
        try:
            client = await self._get_client()
            search_types_response = await client.get(SEARCH_TYPES_URL)
            search_types_response.raise_for_status()
            payload = search_types_response.json().get("payload", [])
            if not payload:
                return False

            download_url = await self._get_full_download_url("Filings")
            head_response = await client.head(download_url)
            return head_response.status_code in {200, 302, 403, 405}
        except Exception:
            logger.exception("[FL] Health check failed")
            return False

    async def _download_full_archives(self, dest: Path) -> dict[str, Path]:
        async def _download_archive(logical_name: str, remote_name: str) -> tuple[str, Path]:
            signed_url = await self._get_full_download_url(remote_name)
            archive_path = dest / f"{logical_name}.zip"
            await self._download_file(signed_url, archive_path)
            return logical_name, archive_path

        downloads = await asyncio.gather(*[
            _download_archive(logical_name, remote_name)
            for logical_name, remote_name in BULK_FILE_TYPES.items()
        ])
        return dict(downloads)

    async def _get_full_download_url(self, file_type: str) -> str:
        client = await self._get_client()
        response = await client.get(
            DOWNLOADS_URL,
            params={"downloadType": "Full", "fileType": file_type},
        )
        response.raise_for_status()
        payload = response.json().get("payload")
        if not payload:
            raise ValueError(f"No download URL returned for Florida {file_type}")
        return payload

    async def _download_file(self, url: str, dest: Path) -> None:
        logger.info("[FL] Downloading %s", dest.name)
        client = await self._get_client()
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            with dest.open("wb") as file_handle:
                async for chunk in response.aiter_bytes():
                    file_handle.write(chunk)

    async def _stream_bulk_archives(self, archive_paths: dict[str, Path]) -> AsyncIterator[ScrapedFiling]:
        debtors = _GroupedRowCursor(
            iter(_iter_grouped_zip_csv_rows(archive_paths["debtors"], "Ucc1FilingNumber"))
        )
        secured_parties = _GroupedRowCursor(
            iter(_iter_grouped_zip_csv_rows(archive_paths["secured_parties"], "Ucc1FilingNumber"))
        )
        events = _GroupedRowCursor(
            iter(_iter_grouped_zip_csv_rows(archive_paths["events"], "Ucc1FilingNumber"))
        )

        total = 0
        for filing_number, filing_rows in _iter_grouped_zip_csv_rows(archive_paths["filings"], "Ucc1FilingNumber"):
            filing = _build_filing(filing_rows[0])

            for row in debtors.take(filing_number):
                party = _build_party_from_bulk_row(row, is_secured=False)
                if party is None:
                    continue
                filing.debtors.append(party)
                filing.raw_data["debtors"].append(row)

            for row in secured_parties.take(filing_number):
                party = _build_party_from_bulk_row(row, is_secured=True)
                if party is None:
                    continue
                filing.secured_parties.append(party)
                filing.raw_data["secured_parties"].append(row)

            for row in events.take(filing_number):
                filing.history.append(_build_history_entry(row))
                filing.raw_data["history"].append(row)

            total += 1
            if total % 50_000 == 0:
                logger.info("[FL] Streamed %s filings", f"{total:,}")
            yield filing
            if self.max_filings is not None and total >= self.max_filings:
                logger.info("[FL] Reached max_filings=%s", f"{self.max_filings:,}")
                break

        logger.info("[FL] Streamed %s filings from production bulk feed", f"{total:,}")
