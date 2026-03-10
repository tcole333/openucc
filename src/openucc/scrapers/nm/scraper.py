"""New Mexico UCC/Lien scraper — REST API with WAF-aware retry.

Data source: enterprise.sos.nm.gov (free public API)
  Search:  GET /api/uccEntitySearch/webSearch?SearchType=Debtor&NameTypeId=2&OrganizationName=...
  Detail:  GET /api/FilingDetail/ucc/<internal_id>/false
  History: GET /api/History/ucc/<record_num>
  Images:  GET /api/report/GetImageByNum/<hash>

The portal labels this "Lien Search" but the API uses "ucc" in all paths.
Case matters: 'ucc' and 'UCC' return JSON; 'lien' returns HTML fallback.

Crawl strategy: Alphabetical prefix search (A*-Z*, 0-9*) to enumerate all filings,
deduplicated by record_num. Each unique filing gets detail + history lookups.
"""
import asyncio
import logging
import string
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import urlencode

import httpx

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.rate_limiter import rate_limiter
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedHistoryEntry,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://enterprise.sos.nm.gov/api"
DOMAIN = "https://enterprise.sos.nm.gov"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://enterprise.sos.nm.gov/search/ucc",
    "Origin": "https://enterprise.sos.nm.gov",
}

MAX_WAF_RETRIES = 3
PREFIX_SEEDS = list(string.digits) + list(string.ascii_uppercase)
MAX_RESULTS_PER_QUERY = 100
MAX_PREFIX_LENGTH = 4
ORG_KEYWORDS = {
    " LLC",
    " INC",
    " CORP",
    " CORPORATION",
    " COMPANY",
    " CO.",
    " BANK",
    " CREDIT UNION",
    " NATIONAL ASSOCIATION",
    " TRUST",
    " TRUSTEE",
    " ESTATE",
    " LP",
    " LLP",
    " LTD",
    " ASSOCIATION",
}


def _parse_date_nm(s: str | None) -> date | None:
    """Parse NM date formats: MM/DD/YYYY, YYYY-MM-DD, YYYY-MM-DDTHH:MM:..."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None

    # MM/DD/YYYY
    if "/" in s:
        parts = s.split("/")
        if len(parts) == 3:
            try:
                return date(int(parts[2]), int(parts[0]), int(parts[1]))
            except (ValueError, IndexError):
                return None

    # ISO with time
    if "T" in s:
        s = s[:10]

    # YYYY-MM-DD
    if len(s) == 10 and s[4] == "-":
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None

    return None


def _infer_name_type(name: str) -> str:
    if not name:
        return "organization"
    upper = f" {name.upper()} "
    if any(keyword in upper for keyword in ORG_KEYWORDS):
        return "organization"
    if "," in name:
        return "individual"
    return "organization"


def _parse_search_party(party_str: str) -> ScrapedParty | None:
    """Parse party from search row format: 'NAME - CITY, ST'."""
    if not party_str:
        return None
    name = party_str.split(" - ")[0].strip()
    if not name:
        return None
    name_type = _infer_name_type(name)

    party = ScrapedParty(
        name=name,
        name_type=name_type,
        organization_name=name if name_type == "organization" else None,
    )

    if " - " in party_str:
        location = party_str.split(" - ", 1)[1].strip()
        if ", " in location:
            city, state = location.rsplit(", ", 1)
            party.address = ScrapedAddress(city=city.strip(), state=state.strip())
        else:
            party.address = ScrapedAddress(city=location)

    return party


def _parse_detail_parties(detail_data: dict) -> tuple[list[ScrapedParty], list[ScrapedParty]]:
    """Extract debtors and secured parties from detail endpoint response."""
    debtors: list[ScrapedParty] = []
    secured: list[ScrapedParty] = []

    detail_fields = {
        item.get("LABEL", ""): item.get("VALUE", "")
        for item in detail_data.get("DRAWER_DETAIL_LIST", [])
    }

    debtor_name = detail_fields.get("Debtor Name", "").strip()
    if debtor_name:
        debtor_type = _infer_name_type(debtor_name)
        debtor = ScrapedParty(
            name=debtor_name,
            name_type=debtor_type,
            organization_name=debtor_name if debtor_type == "organization" else None,
        )
        debtor_addr = detail_fields.get("Debtor Address", "").strip()
        if debtor_addr:
            debtor.address = _parse_address(debtor_addr)
        debtors.append(debtor)

    party_name = detail_fields.get("Secured Party Name", "").strip()
    if party_name:
        party_type = _infer_name_type(party_name)
        sp = ScrapedParty(
            name=party_name,
            name_type=party_type,
            organization_name=party_name if party_type == "organization" else None,
        )
        party_addr = detail_fields.get("Secured Party Address", "").strip()
        if party_addr:
            sp.address = _parse_address(party_addr)
        secured.append(sp)

    return debtors, secured


def _parse_address(addr_str: str) -> ScrapedAddress:
    """Parse an address string into ScrapedAddress.

    Handles both multi-line format (newline-separated) and single-line
    comma-separated format (e.g. "PO Box 608, Albuquerque, NM 87103").
    """
    lines = [ln.strip() for ln in addr_str.replace("\r\n", "\n").split("\n") if ln.strip()]
    if not lines:
        return ScrapedAddress()

    # If single line with commas, split on commas instead
    if len(lines) == 1 and ", " in lines[0]:
        parts = [p.strip() for p in lines[0].split(",")]
        if len(parts) >= 2:
            # Last part should be "ST ZIP" or "ST"
            last = parts[-1].strip()
            tokens = last.split()
            state = None
            zip_code = None
            if len(tokens) >= 2 and len(tokens[0]) == 2 and tokens[0].isalpha():
                state = tokens[0].upper()
                zip_code = tokens[1]
            elif len(tokens) == 1 and len(tokens[0]) == 2 and tokens[0].isalpha():
                state = tokens[0].upper()
            else:
                # Can't parse state/zip, treat whole thing as line1
                return ScrapedAddress(line1=lines[0])

            city = parts[-2].strip() if len(parts) >= 2 else None
            line1 = ", ".join(parts[:-2]).strip() if len(parts) > 2 else None

            return ScrapedAddress(
                line1=line1,
                city=city,
                state=state,
                zip=zip_code,
            )
        return ScrapedAddress(line1=lines[0])

    if len(lines) == 1:
        return ScrapedAddress(line1=lines[0])

    # Multi-line: last line is typically "CITY, ST ZIP" or "CITY, ST"
    last = lines[-1]
    address = ScrapedAddress(line1=lines[0])
    if len(lines) > 2:
        address.line2 = lines[1]

    if ", " in last:
        city_part, rest = last.rsplit(", ", 1)
        address.city = city_part.strip()
        parts = rest.strip().split()
        if parts:
            address.state = parts[0]
        if len(parts) > 1:
            address.zip = parts[1]
    else:
        address.city = last

    return address


def _parse_history(history_data: dict) -> list[ScrapedHistoryEntry]:
    """Parse history endpoint response into ScrapedHistoryEntry list."""
    entries: list[ScrapedHistoryEntry] = []
    for amendment in history_data.get("AMENDMENT_LIST", []):
        dl = amendment.get("DOWNLOAD_LINK", "")
        image_url = f"https://enterprise.sos.nm.gov{dl}" if dl else None
        entries.append(
            ScrapedHistoryEntry(
                action_type=amendment.get("AMENDMENT_TYPE"),
                action_date=_parse_date_nm(amendment.get("AMENDMENT_DATE")),
                action_filing_number=amendment.get("AMENDMENT_NUM"),
                description=image_url,
                raw_data=amendment,
            )
        )
    return entries


@register_scraper
class NewMexicoScraper(BaseScraper):
    """New Mexico UCC scraper — REST API with WAF-aware retry."""

    jurisdiction = "NM"
    tier = 1
    data_source_type = "rest_api"
    implementation_status = "validated"
    coverage_level = "partial"
    coverage_notes = (
        "Prefix enumeration on the public search surface returns mixed debtor types, "
        "including some individuals, but the dedicated individual-name API is not "
        "prefix-enumerable enough to prove exhaustive person coverage."
    )
    supports_individual_debtors = True
    enumeration_strategy = "prefix"
    validation_level = "end_to_end"
    rate_limit_seconds = 4.0

    def __init__(self, *, max_filings: int | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self.max_filings = max_filings
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(headers=HEADERS, timeout=30.0)
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _request(self, url: str) -> dict | None:
        """Make API request with rate limiting and WAF retry."""
        client = await self._get_client()

        for retry in range(MAX_WAF_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 403 and retry < MAX_WAF_RETRIES:
                    wait = (2**retry) * 10
                    logger.warning("[NM] WAF 403 on %s, waiting %ds (retry %d)", url, wait, retry + 1)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[NM] HTTP %d for %s", e.response.status_code, url)
                return None
            except httpx.RequestError as e:
                logger.error("[NM] Request error for %s: %s", url, e)
                return None

        return None

    async def _search(self, query: str) -> dict | None:
        """Search NM UCC filings by the generic debtor prefix surface."""
        params = {
            "SEARCH_VALUE": "",
            "SearchType": "Debtor",
            "SearchLapsed": "true",
            "NameTypeId": "2",
            "firstName": "",
            "middleName": "",
            "lastName": "",
            "suffix": "",
            "OrganizationName": query,
            "SearchCity": "",
            "SearchState": "",
        }
        url = f"{BASE_URL}/uccEntitySearch/webSearch?{urlencode(params)}"
        return await self._request(url)

    async def _search_individual(self, first_name: str, last_name: str) -> dict | None:
        """Search the explicit individual-debtor surface with exact/near-exact names."""
        params = {
            "SEARCH_VALUE": "",
            "SearchType": "Debtor",
            "SearchLapsed": "true",
            "NameTypeId": "1",
            "firstName": first_name,
            "middleName": "",
            "lastName": last_name,
            "suffix": "",
            "OrganizationName": "",
            "SearchCity": "",
            "SearchState": "",
        }
        url = f"{BASE_URL}/uccEntitySearch/webSearch?{urlencode(params)}"
        return await self._request(url)

    async def _get_detail(self, internal_id: int | str) -> dict | None:
        """Get filing detail by internal ID."""
        url = f"{BASE_URL}/FilingDetail/ucc/{internal_id}/false"
        return await self._request(url)

    async def _get_history(self, record_num: str) -> dict | None:
        """Get filing history by record number."""
        url = f"{BASE_URL}/History/ucc/{record_num}"
        return await self._request(url)

    async def _iter_search_rows(self, prefix: str) -> AsyncIterator[dict[str, Any]]:
        data = await self._search(prefix)
        if not data:
            return

        rows = [row for row in data.get("rows", {}).values() if isinstance(row, dict)]
        logger.info("[NM] Prefix '%s': %d results", prefix, len(rows))

        if len(rows) >= MAX_RESULTS_PER_QUERY and len(prefix) < MAX_PREFIX_LENGTH:
            logger.info("[NM] Prefix '%s' hit %d results, subdividing", prefix, len(rows))
            for seed in PREFIX_SEEDS:
                async for row in self._iter_search_rows(prefix + seed):
                    yield row
            return

        if len(rows) >= MAX_RESULTS_PER_QUERY:
            logger.warning(
                "[NM] Prefix '%s' still hit %d results at max depth",
                prefix,
                len(rows),
            )

        for row in rows:
            yield row

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl NM UCC filings via prefix search on the public debtor surface."""
        seen_record_nums: set[str] = set()

        try:
            for prefix in PREFIX_SEEDS:
                logger.info("[NM] Searching prefix '%s*'...", prefix)
                async for row in self._iter_search_rows(prefix):
                    record_num = row.get("RECORD_NUM")
                    if not record_num or record_num in seen_record_nums:
                        continue
                    seen_record_nums.add(record_num)

                    filing = await self._build_filing(row)
                    if filing:
                        yield filing
                        if self.max_filings is not None and len(seen_record_nums) >= self.max_filings:
                            logger.info("[NM] Reached max_filings=%s", f"{self.max_filings:,}")
                            return

            logger.info("[NM] Crawl complete: %d unique filings", len(seen_record_nums))
        finally:
            await self.close()

    async def _build_filing(self, search_row: dict) -> ScrapedFiling | None:
        """Build a ScrapedFiling from a search row + detail + history lookups."""
        title = search_row.get("TITLE", ["?"])
        if isinstance(title, list):
            title = title[0] if title else "?"

        record_num = search_row.get("RECORD_NUM", title)
        internal_id = search_row.get("ID")
        status = (search_row.get("STATUS") or "active").lower()
        filing_date_raw = search_row.get("FILING_DATE", "")
        lapse_date_raw = search_row.get("LAPSE_DATE", "")

        # Parse dates — format is "M/D/YYYY H:MM AM", take date part only
        filing_date = _parse_date_nm(filing_date_raw.split(" ")[0] if filing_date_raw else "")
        lapse_date = _parse_date_nm(lapse_date_raw.split(" ")[0] if lapse_date_raw else "")

        # Fetch detail and history
        detail_data = await self._get_detail(internal_id) if internal_id else None
        history_data = await self._get_history(record_num) if record_num else None

        # Build parties
        if detail_data:
            debtors, secured = _parse_detail_parties(detail_data)
        else:
            debtors = []
            secured = []
            d = _parse_search_party(search_row.get("DEBTOR", ""))
            if d:
                debtors.append(d)
            s = _parse_search_party(search_row.get("SEC_PARTY", ""))
            if s:
                secured.append(s)

        # Build history
        history = _parse_history(history_data) if history_data else []

        # Build image URL from first history entry with a download link
        image_url = None
        if history_data:
            for a in history_data.get("AMENDMENT_LIST", []):
                dl = a.get("DOWNLOAD_LINK", "")
                if dl:
                    image_url = f"https://enterprise.sos.nm.gov{dl}"
                    break

        return ScrapedFiling(
            jurisdiction="NM",
            filing_number=record_num,
            filing_type="initial",
            filing_type_detail=search_row.get("RECORD_TYPE"),
            filing_category="ucc",
            filing_date=filing_date,
            lapse_date=lapse_date,
            status=status,
            image_url=image_url,
            source_url="https://enterprise.sos.nm.gov/search/ucc",
            raw_data={"search": search_row, "detail": detail_data, "history": history_data},
            debtors=debtors,
            secured_parties=secured,
            history=history,
        )

    async def health_check(self) -> bool:
        """Test API accessibility."""
        try:
            data = await self._search("TEST")
            await self.close()
            return data is not None
        except Exception:
            logger.exception("[NM] Health check failed")
            return False
