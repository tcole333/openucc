"""Legacy Florida Federal Lien Registration (FLR) scraper — SFTP bulk download + fixed-width parser.

Data source: sftp.floridados.gov (Public / PubAccess1845!)
  Quarterly: /Public/doc/Quarterly/FLR/ — flrd.zip, flrs.zip, flrf.zip, flre.zip
  Weekly:    /Public/doc/FLR/{DEBTORS,SECURED,FILINGS,EVENTS}/

Format: Fixed-width ASCII (COBOL PIC layout)
  Filings:  82 chars/record
  Debtors:  206 chars/record
  Secured:  206 chars/record (same layout as debtors)
  Events:   135 chars/record (compact format)

NOTE: This is FLR (Federal Lien Registration), NOT commercial UCC Article 9.
~99% of secured parties are IRS. Commercial UCC filings are at floridaucc.com
(separate system, not accessible via SFTP).
"""
import logging
import tempfile
import zipfile
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedHistoryEntry,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

SFTP_HOST = "sftp.floridados.gov"
SFTP_PORT = 22
SFTP_USER = "Public"
SFTP_PASS = "PubAccess1845!"  # noqa: S105 — public credentials published by FL DoS
QUARTERLY_DIR = "/Public/doc/Quarterly/FLR"
WEEKLY_BASE = "/Public/doc/FLR"

# Fixed-width field definitions from FLRreadme.txt (COBOL PIC layout)
# (start_pos, length, field_name)

FILING_FIELDS = [
    (0, 12, "doc_number"),
    (12, 8, "filing_date"),       # MMDDYYYY
    (20, 5, "pages"),
    (25, 5, "total_pages"),
    (30, 1, "filing_status"),     # A=Active, T=Terminated, L=Lapsed
    (31, 1, "filing_type"),       # U=UCC Lien, F=FLR (Federal Lien)
    (32, 8, "assessment_date"),   # MMDDYYYY
    (40, 8, "cancellation_date"), # MMDDYYYY (00000000 if none)
    (48, 8, "expiration_date"),   # MMDDYYYY
    (56, 1, "trans_utility"),     # Y/N
    (57, 5, "event_count"),
    (62, 5, "total_deb_ctr"),
    (67, 5, "total_sec_ctr"),
    (72, 5, "cur_deb_ctr"),
    (77, 5, "cur_sec_ctr"),
]

DEBTOR_FIELDS = [
    (0, 1, "filing_type_flag"),   # F=FLR
    (1, 12, "doc_number"),
    (13, 55, "name"),
    (68, 1, "name_format"),       # C=Corporate, P=Personal
    (69, 44, "address1"),
    (113, 44, "address2"),
    (157, 28, "city"),
    (185, 2, "state"),
    (187, 9, "zip_code"),
    (196, 2, "country"),
    (198, 5, "seq_ctr"),
    (203, 1, "rel_to_filing"),    # C=Current
    (204, 1, "orig_party"),
    (205, 1, "filing_status"),
]

SECURED_FIELDS = DEBTOR_FIELDS  # Same layout

EVENT_FIELDS = [
    (0, 12, "doc_number"),
    (12, 12, "orig_doc_number"),
    (28, 8, "event_date"),        # MMDDYYYY
    (59, 3, "action_code"),       # COR, COD, A, C, T, R, BAN, PR, SUB, ASG
    (62, 70, "verbage"),
]

STATUS_MAP = {"A": "active", "T": "terminated", "L": "lapsed"}
TYPE_MAP = {"U": "ucc_lien", "F": "federal_lien"}
ACTION_MAP = {
    "COR": "certificate_of_release",
    "COD": "certificate_of_discharge",
    "A": "amendment",
    "C": "continuation",
    "T": "termination",
    "R": "release",
    "BAN": "bankruptcy",
    "PR": "partial_release",
    "SUB": "subordination",
    "ASG": "assignment",
}


def _parse_date_mmddyyyy(s: str | None) -> date | None:
    """Parse MMDDYYYY to date object."""
    if not s:
        return None
    s = s.strip()
    if not s or s == "00000000" or len(s) < 8:
        return None
    try:
        month, day, year = int(s[0:2]), int(s[2:4]), int(s[4:8])
        if year == 9999:
            return None
        return date(year, month, day)
    except (ValueError, IndexError):
        return None


def _parse_line(line: str, fields: list[tuple[int, int, str]]) -> dict[str, str | None]:
    """Parse a fixed-width line into a dict."""
    result: dict[str, str | None] = {}
    for start, length, name in fields:
        if start + length <= len(line):
            val = line[start : start + length].strip()
            result[name] = val if val else None
        else:
            result[name] = None
    return result


def _build_party(rec: dict[str, str | None], is_secured: bool = False) -> ScrapedParty | None:
    """Build a ScrapedParty from a debtor/secured record."""
    name = rec.get("name")
    if not name:
        return None

    name_format = rec.get("name_format", "C")
    is_individual = name_format == "P"

    addr_line1 = rec.get("address1")
    addr_line2 = rec.get("address2")

    return ScrapedParty(
        name=name,
        name_type="individual" if is_individual else "organization",
        organization_name=name if not is_individual else None,
        address=ScrapedAddress(
            line1=addr_line1,
            line2=addr_line2,
            city=rec.get("city"),
            state=rec.get("state"),
            zip=rec.get("zip_code"),
            country=rec.get("country") or "US",
        ),
    )


def _get_paramiko():
    """Import paramiko with helpful error message."""
    try:
        import paramiko

        return paramiko
    except ImportError as e:
        raise ImportError(
            "paramiko is required for the FL scraper. "
            "Install it with: uv pip install openucc[sftp]"
        ) from e


@register_scraper
class FloridaScraper(BaseScraper):
    """Florida FLR scraper — SFTP bulk download + fixed-width parser."""

    jurisdiction = "FL"
    tier = 1
    data_source_type = "sftp_bulk"
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = "Federal Lien Registration bulk feed, not broad commercial Article 9 UCC coverage."
    supports_incremental = True
    supports_individual_debtors = True
    enumeration_strategy = "bulk"
    rate_limit_seconds = 0.0  # No rate limit needed for SFTP bulk

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Download quarterly bulk files via SFTP, parse, and yield filings."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            await self._download_quarterly(tmp_path)
            async for filing in self._parse_directory(tmp_path):
                yield filing

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        """Download weekly incremental files and yield filings."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            await self._download_weekly(tmp_path)
            async for filing in self._parse_directory(tmp_path):
                if filing.filing_date and filing.filing_date >= since:
                    yield filing

    async def health_check(self) -> bool:
        """Check SFTP connectivity."""
        paramiko = _get_paramiko()
        try:
            transport = paramiko.Transport((SFTP_HOST, SFTP_PORT))
            transport.connect(username=SFTP_USER, password=SFTP_PASS)
            sftp = paramiko.SFTPClient.from_transport(transport)
            sftp.listdir(QUARTERLY_DIR)
            sftp.close()
            transport.close()
            return True
        except Exception:
            logger.exception("[FL] SFTP health check failed")
            return False

    async def _download_quarterly(self, dest: Path) -> None:
        """Download and extract quarterly FLR ZIPs via SFTP."""
        paramiko = _get_paramiko()
        logger.info("[FL] Connecting to %s...", SFTP_HOST)
        transport = paramiko.Transport((SFTP_HOST, SFTP_PORT))
        transport.connect(username=SFTP_USER, password=SFTP_PASS)
        sftp = paramiko.SFTPClient.from_transport(transport)

        try:
            items = sftp.listdir(QUARTERLY_DIR)
            zip_dir = dest / "quarterly"
            zip_dir.mkdir(parents=True, exist_ok=True)

            for fname in sorted(items):
                if not fname.lower().endswith(".zip"):
                    continue
                remote_path = f"{QUARTERLY_DIR}/{fname}"
                local_path = zip_dir / fname
                logger.info("[FL] Downloading %s", fname)
                sftp.get(remote_path, str(local_path))

            # Extract ZIPs
            extract_dir = dest / "extracted"
            extract_dir.mkdir(exist_ok=True)
            for zf in zip_dir.glob("*.zip"):
                logger.info("[FL] Extracting %s", zf.name)
                with zipfile.ZipFile(zf) as z:
                    z.extractall(extract_dir)
        finally:
            sftp.close()
            transport.close()

    async def _download_weekly(self, dest: Path) -> None:
        """Download weekly incremental files via SFTP."""
        paramiko = _get_paramiko()
        logger.info("[FL] Connecting to %s for weekly files...", SFTP_HOST)
        transport = paramiko.Transport((SFTP_HOST, SFTP_PORT))
        transport.connect(username=SFTP_USER, password=SFTP_PASS)
        sftp = paramiko.SFTPClient.from_transport(transport)

        try:
            for subdir in ["FILINGS", "DEBTORS", "SECURED", "EVENTS"]:
                remote_dir = f"{WEEKLY_BASE}/{subdir}"
                local_dir = dest / "weekly" / subdir.lower()
                local_dir.mkdir(parents=True, exist_ok=True)

                try:
                    items = sftp.listdir(remote_dir)
                    txt_files = [f for f in items if f.lower().endswith(".txt")]
                    for fname in sorted(txt_files)[-10:]:  # Last 10 weeks
                        remote_path = f"{remote_dir}/{fname}"
                        local_path = local_dir / fname
                        logger.info("[FL] Downloading %s/%s", subdir, fname)
                        sftp.get(remote_path, str(local_path))
                except Exception:
                    logger.warning("[FL] Cannot access %s", remote_dir)
        finally:
            sftp.close()
            transport.close()

    async def _parse_directory(self, base_dir: Path) -> AsyncIterator[ScrapedFiling]:
        """Parse all data files in directory, yielding ScrapedFiling objects.

        Processing order matters: filings first, then debtors/secured, then events.
        """
        files: list[Path] = []
        for search_dir in [base_dir / "extracted", base_dir / "weekly"]:
            if search_dir.exists():
                for ext in ("*.txt", "*.TXT", "*.dat", "*.DAT"):
                    files.extend(sorted(search_dir.rglob(ext)))
        files = [f for f in files if f.is_file() and f.stat().st_size > 100 and "readme" not in f.name.lower()]

        # Sort: filings → debtors → secured → events
        def _sort_key(f: Path) -> int:
            fn = f.name.lower()
            if "flrf" in fn or "filing" in fn:
                return 0
            if "flrd" in fn or "debtor" in fn:
                return 1
            if "flrs" in fn or "secured" in fn:
                return 2
            if "flre" in fn or "event" in fn:
                return 3
            return 4

        files.sort(key=_sort_key)

        # Build filings in memory, then yield
        filings: dict[str, ScrapedFiling] = {}

        for filepath in files:
            fname = filepath.name.lower()
            if "flrf" in fname or "filing" in fname:
                self._parse_filings_file(filepath, filings)
            elif "flrd" in fname or "debtor" in fname:
                self._parse_party_file(filepath, filings, is_secured=False)
            elif "flrs" in fname or "secured" in fname:
                self._parse_party_file(filepath, filings, is_secured=True)
            elif "flre" in fname or "event" in fname:
                self._parse_events_file(filepath, filings)

        logger.info("[FL] Parsed %d unique filings", len(filings))
        for filing in filings.values():
            yield filing

    def _parse_filings_file(self, filepath: Path, filings: dict[str, ScrapedFiling]) -> None:
        """Parse a filings file (82 chars/record) into the filings dict."""
        count = 0
        with open(filepath, encoding="latin-1", errors="replace") as f:
            for line in f:
                if len(line.strip()) < 30:
                    continue
                rec = _parse_line(line, FILING_FIELDS)
                doc_num = rec.get("doc_number")
                if not doc_num:
                    continue

                status = STATUS_MAP.get(rec.get("filing_status", ""), "active")
                filing_type = TYPE_MAP.get(rec.get("filing_type", ""), rec.get("filing_type"))
                # FLR filings are ~99% IRS federal liens
                category = "irs_lien" if rec.get("filing_type") == "F" else "ucc"

                filings[doc_num] = ScrapedFiling(
                    jurisdiction="FL",
                    filing_number=doc_num,
                    filing_type=filing_type,
                    filing_type_detail=rec.get("filing_type"),
                    filing_category=category,
                    filing_date=_parse_date_mmddyyyy(rec.get("filing_date")),
                    lapse_date=_parse_date_mmddyyyy(rec.get("expiration_date")),
                    status=status,
                    raw_data=rec,
                )
                count += 1

        logger.info("[FL] Parsed %d filing records from %s", count, filepath.name)

    def _parse_party_file(
        self, filepath: Path, filings: dict[str, ScrapedFiling], *, is_secured: bool
    ) -> None:
        """Parse a debtors or secured parties file (206 chars/record)."""
        fields = SECURED_FIELDS if is_secured else DEBTOR_FIELDS
        count = 0
        with open(filepath, encoding="latin-1", errors="replace") as f:
            for line in f:
                if len(line.strip()) < 60:
                    continue
                rec = _parse_line(line, fields)
                doc_num = rec.get("doc_number")
                if not doc_num or not rec.get("name"):
                    continue

                # Create stub filing if not yet seen
                if doc_num not in filings:
                    status = STATUS_MAP.get(rec.get("filing_status", ""), "active")
                    filings[doc_num] = ScrapedFiling(
                        jurisdiction="FL",
                        filing_number=doc_num,
                        filing_type="unknown",
                        status=status,
                    )

                party = _build_party(rec, is_secured=is_secured)
                if party:
                    if is_secured:
                        filings[doc_num].secured_parties.append(party)
                    else:
                        filings[doc_num].debtors.append(party)
                    count += 1

        label = "secured party" if is_secured else "debtor"
        logger.info("[FL] Parsed %d %s records from %s", count, label, filepath.name)

    def _parse_events_file(self, filepath: Path, filings: dict[str, ScrapedFiling]) -> None:
        """Parse an events file (135 chars/record) into history entries."""
        count = 0
        with open(filepath, encoding="latin-1", errors="replace") as f:
            for line in f:
                if len(line.strip()) < 30:
                    continue
                rec = _parse_line(line, EVENT_FIELDS)
                orig_doc = rec.get("orig_doc_number")
                if not orig_doc:
                    continue

                # Create stub filing if not yet seen
                if orig_doc not in filings:
                    filings[orig_doc] = ScrapedFiling(
                        jurisdiction="FL",
                        filing_number=orig_doc,
                        filing_type="unknown",
                        status="active",
                    )

                action_code = rec.get("action_code", "")
                action_type = ACTION_MAP.get(action_code, action_code.lower() if action_code else None)

                entry = ScrapedHistoryEntry(
                    action_type=action_type,
                    action_date=_parse_date_mmddyyyy(rec.get("event_date")),
                    action_filing_number=rec.get("doc_number"),
                    description=rec.get("verbage"),
                    raw_data=rec,
                )
                filings[orig_doc].history.append(entry)
                count += 1

        logger.info("[FL] Parsed %d event records from %s", count, filepath.name)
