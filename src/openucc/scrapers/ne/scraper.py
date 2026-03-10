"""Nebraska UCC scraper — REST API on business.nebraska.gov (React SPA backend).

Data source: business.nebraska.gov/api/UCCEntitySearch/webSearch (free, public)
  New system launched Dec 2025. React SPA with .NET REST API backend.
  Returns JSON with filing number, debtor, secured party, status, dates.
  Max 100 results per query — must enumerate by date range.

Debtor/secured party names include city/state: "NAME - CITY, ST".

Crawl strategy: Day-by-day date enumeration from earliest date to
processed-through date. If a single day hits 100 results, subdivide
alphabetically. Dedup by filing number (RECORD_NUM).

Note: SSL cert on business.nebraska.gov has chain issues — requires verify=False.
"""

import logging
import re
import string
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.rate_limiter import rate_limiter
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.tls_client import tls_request, tls_session
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

API_BASE = "https://business.nebraska.gov/api"
SEARCH_URL = f"{API_BASE}/UCCEntitySearch/webSearch"
DOMAIN = "https://business.nebraska.gov"

MAX_RESULTS = 100
DEFAULT_START_DATE = date(2000, 1, 1)
PREFIX_SEEDS = list(string.digits) + list(string.ascii_uppercase)
MAX_PREFIX_LENGTH = 3

FILING_TYPE_MAP = {
    "ucc financing statement": "initial",
    "amendment": "amendment",
    "effective financing statement": "initial",
    "continuation": "continuation",
    "termination": "termination",
    "assignment": "assignment",
    "notice of state tax lien": "state_tax_lien",
    "notice of federal tax lien": "federal_tax_lien",
    "release of state tax lien": "release",
    "release of federal tax lien": "release",
}

FILING_CATEGORY_MAP = {
    "ucc financing statement": "ucc",
    "amendment": "ucc",
    "effective financing statement": "ucc",
    "continuation": "ucc",
    "termination": "ucc",
    "assignment": "ucc",
    "notice of state tax lien": "state_tax_lien",
    "notice of federal tax lien": "federal_tax_lien",
    "release of state tax lien": "state_tax_lien",
    "release of federal tax lien": "federal_tax_lien",
}


def _parse_date_ne(s: str | None) -> date | None:
    """Parse NE date format: 'MM/DD/YYYY'."""
    if not s or not s.strip():
        return None
    try:
        dt = datetime.strptime(s.strip(), "%m/%d/%Y")
        if dt.year >= 9999:
            return None
        return dt.date()
    except ValueError:
        return None


def _parse_party_field(field: str) -> tuple[str, str | None, str | None]:
    """Parse NE party field: 'NAME - CITY, ST' -> (name, city, state).

    Examples:
        'ACME EQUIPMENT & RENTAL - MONROE, NE' -> ('ACME EQUIPMENT & RENTAL', 'MONROE', 'NE')
        'SMITH, JOHN - OMAHA, NE' -> ('SMITH, JOHN', 'OMAHA', 'NE')
        '' -> ('', None, None)
    """
    if not field or not field.strip():
        return ("", None, None)

    field = field.strip()

    # Split on last " - " to separate name from location
    m = re.match(r'^(.+?)\s+-\s+(.+)$', field)
    if not m:
        return (field, None, None)

    name = m.group(1).strip()
    location = m.group(2).strip()

    # Parse "CITY, ST" from location
    loc_m = re.match(r'^(.+?),\s*([A-Z]{2})$', location)
    if loc_m:
        return (name, loc_m.group(1).strip(), loc_m.group(2))

    return (name, location, None)


def parse_search_results(data: dict) -> list[dict]:
    """Parse NE webSearch JSON response into filing dicts.

    Returns list of dicts with: filing_number, record_num, id, ucc_record_id,
    debtor, secured_party, record_type, status, filing_date, lapse_date.
    """
    rows = data.get("rows", {})
    if not rows:
        return []

    results = []
    for _key, row in rows.items():
        title = row.get("TITLE", [])
        filing_number = title[0] if title else ""
        if not filing_number:
            continue

        results.append({
            "filing_number": filing_number,
            "record_num": (row.get("RECORD_NUM") or "").strip(),
            "id": row.get("ID"),
            "ucc_record_id": row.get("UCC_RECORD_ID"),
            "debtor": (row.get("DEBTOR") or "").strip(),
            "record_type": (row.get("RECORD_TYPE") or "").strip(),
            "secured_party": (row.get("SEC_PARTY") or "").strip(),
            "status": (row.get("STATUS") or "").strip(),
            "filing_date": (row.get("FILING_DATE") or "").strip(),
            "lapse_date": (row.get("LAPSE_DATE") or "").strip(),
            "page_count": row.get("PAGE_COUNT"),
        })

    return results


def _dedupe_results(results: list[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen: set[str] = set()
    for result in results:
        filing_number = result.get("filing_number")
        if not filing_number or filing_number in seen:
            continue
        seen.add(filing_number)
        deduped.append(result)
    return deduped


def _build_scraped_filing(result: dict) -> ScrapedFiling:
    """Build ScrapedFiling from a parsed search result."""
    filing_number = result["filing_number"]
    record_type_raw = result.get("record_type", "")
    record_type_lower = record_type_raw.lower()

    filing_type = FILING_TYPE_MAP.get(record_type_lower, "initial")
    filing_category = FILING_CATEGORY_MAP.get(record_type_lower, "ucc")
    filing_date = _parse_date_ne(result.get("filing_date"))
    lapse_date = _parse_date_ne(result.get("lapse_date"))

    status_raw = (result.get("status") or "Active").lower()
    if status_raw == "lapsed":
        status = "lapsed"
    elif status_raw == "terminated":
        status = "terminated"
    else:
        status = "active"

    # Build debtor
    debtors = []
    debtor_raw = result.get("debtor", "")
    if debtor_raw:
        name, city, state = _parse_party_field(debtor_raw)
        address = ScrapedAddress(city=city, state=state)
        debtors.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=address,
        ))

    # Build secured party
    secured_parties = []
    sp_raw = result.get("secured_party", "")
    if sp_raw:
        name, city, state = _parse_party_field(sp_raw)
        address = ScrapedAddress(city=city, state=state)
        secured_parties.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=address,
        ))

    return ScrapedFiling(
        jurisdiction="NE",
        filing_number=filing_number,
        filing_type=filing_type,
        filing_type_detail=record_type_raw,
        filing_category=filing_category,
        filing_date=filing_date,
        lapse_date=lapse_date,
        status=status,
        debtors=debtors,
        secured_parties=secured_parties,
        source_url="https://business.nebraska.gov/search/ucc",
        raw_data=result,
    )


@register_scraper
class NebraskaScraper(BaseScraper):
    """Nebraska UCC scraper — REST API via business.nebraska.gov."""

    jurisdiction = "NE"
    tier = 2
    data_source_type = "json_api"
    implementation_status = "validated"
    coverage_level = "partial"
    coverage_notes = (
        "Date-range enumeration is implemented with recursive organization-name "
        "subdivision, but the public API does not expose a working person-name "
        "search surface."
    )
    supports_incremental = True
    supports_individual_debtors = False
    enumeration_strategy = "date_range"
    validation_level = "end_to_end"
    rate_limit_seconds = 1.0

    def __init__(self) -> None:
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _search(
        self,
        session,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        org_name: str = "",
    ) -> list[dict]:
        """Execute a webSearch query and return parsed results."""
        params = {
            "SEARCH_VALUE": "",
            "SearchType": "Debtor",
            "NameTypeId": "2",
            "OrganizationName": org_name,
            "SearchLapsed": "true",
            "startDate": start_date or "",
            "endDate": end_date or "",
        }

        resp = await tls_request(
            session, "GET", SEARCH_URL,
            domain=DOMAIN,
            params=params,
        )

        if resp.status_code != 200:
            logger.error("[NE] HTTP %d for search", resp.status_code)
            return []

        return parse_search_results(resp.json())

    async def _get_processed_through_date(self, session) -> date | None:
        """Get the date through which data has been processed."""
        resp = await tls_request(
            session, "GET", f"{API_BASE}/ProcessedThroughDate/GetAll",
            domain=DOMAIN,
        )
        if resp.status_code != 200:
            return None

        try:
            dates = resp.json()
            for d in dates:
                if d.get("sourceTypeId") in (1999, 2000):
                    date_str = d.get("processedThroughDate", "")
                    if date_str:
                        return datetime.fromisoformat(date_str.split("T")[0]).date()
        except (ValueError, KeyError, TypeError):
            pass
        return None

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl NE UCC filings via date-range enumeration."""
        seen: set[str] = set()
        total = 0

        async with tls_session(proxy=None, timeout=60) as session:
            # SSL cert has chain issues
            session.verify = False

            # Determine end date
            end = await self._get_processed_through_date(session)
            if not end:
                end = date.today() - timedelta(days=3)
            logger.info("[NE] Processing filings through %s", end)

            current = DEFAULT_START_DATE

            while current <= end:
                date_str = current.strftime("%Y-%m-%d")
                logger.info("[NE] Searching date %s...", date_str)

                results = await self._search(
                    session, start_date=date_str, end_date=date_str
                )

                if len(results) >= MAX_RESULTS:
                    # Hit the limit — subdivide alphabetically
                    logger.info("[NE] Date %s hit %d results, subdividing", date_str, len(results))
                    results = await self._search_subdivided(session, date_str)

                for r in results:
                    fn = r["filing_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    filing = _build_scraped_filing(r)
                    total += 1
                    yield filing

                current += timedelta(days=1)

            logger.info("[NE] Crawl complete: %d unique filings", total)

    async def _search_subdivided(self, session, date_str: str, prefix: str = "") -> list[dict]:
        """Recursively subdivide a capped date search by deterministic org prefixes."""
        results = await self._search(
            session,
            start_date=date_str,
            end_date=date_str,
            org_name=prefix,
        )

        if len(results) < MAX_RESULTS:
            return results

        if len(prefix) >= MAX_PREFIX_LENGTH:
            logger.warning(
                "[NE] Prefix '%s' on %s still hit %d results at max depth",
                prefix or "<blank>",
                date_str,
                len(results),
            )
            return results

        logger.info(
            "[NE] Date %s prefix '%s' hit %d results, subdividing",
            date_str,
            prefix or "<blank>",
            len(results),
        )

        all_results: list[dict] = []
        for seed in PREFIX_SEEDS:
            child_results = await self._search_subdivided(session, date_str, prefix + seed)
            all_results.extend(child_results)

        if not prefix:
            for result in results:
                if not result.get("debtor"):
                    all_results.append(result)

        return _dedupe_results(all_results)

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        """Fetch filings from a specific date onwards."""
        seen: set[str] = set()

        async with tls_session(proxy=None, timeout=60) as session:
            session.verify = False

            end = await self._get_processed_through_date(session)
            if not end:
                end = date.today() - timedelta(days=3)

            current = since
            while current <= end:
                date_str = current.strftime("%Y-%m-%d")
                results = await self._search(
                    session, start_date=date_str, end_date=date_str
                )

                if len(results) >= MAX_RESULTS:
                    results = await self._search_subdivided(session, date_str)

                for r in results:
                    fn = r["filing_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    filing = _build_scraped_filing(r)
                    yield filing

                current += timedelta(days=1)

    async def health_check(self) -> bool:
        """Check if the NE API is accessible."""
        try:
            async with tls_session(timeout=15) as session:
                session.verify = False
                resp = await tls_request(
                    session, "GET", f"{API_BASE}/ProcessedThroughDate/GetAll",
                    domain=DOMAIN,
                    rate_limit=False,
                )
                return resp.status_code == 200
        except Exception:
            logger.exception("[NE] Health check failed")
            return False
