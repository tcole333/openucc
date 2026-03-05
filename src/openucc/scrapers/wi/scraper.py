"""Wisconsin UCC scraper — JSON API via DFI (Department of Financial Institutions).

Data source: wimsapi.dfi.wi.gov (free, public, no authentication)
  Search: POST /api/uccsearchquery/getuccsearchresults (JSON)
  Detail: GET /api/uccsearchquery/getdetailsbylien?lienNumber={num} (JSON)

The frontend at wims.dfi.wi.gov enforces reCAPTCHA v2, but the backend API
has no CAPTCHA, no session, no cookies, and no auth — fully accessible via
direct HTTP requests. Only needs Origin/Referer headers for CORS.

Search results include debtor name, secured party name, filing type, date,
lapse date, city/state. Detail adds full debtor address.

API returns one row per debtor name variant on a filing — same lienNumber
appears multiple times with different fullName. Must dedup by lienNumber.

Crawl strategy: Alphabetical prefix search (A-Z) on org debtor name with
"startsWith" mode. Results paginated (up to 100 per page). Subdivide if
total count exceeds threshold.
"""

import asyncio
import logging
import string
from collections.abc import AsyncIterator
from datetime import date, datetime

import httpx

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.rate_limiter import rate_limiter
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

API_BASE = "https://wimsapi.dfi.wi.gov/api/uccsearchquery"
DOMAIN = "https://wimsapi.dfi.wi.gov"
SEARCH_URL = f"{API_BASE}/getuccsearchresults"
DETAIL_URL = f"{API_BASE}/getdetailsbylien"
PORTAL_URL = "https://wims.dfi.wi.gov"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Origin": "https://wims.dfi.wi.gov",
    "Referer": "https://wims.dfi.wi.gov/",
}

MAX_RETRIES = 3
ALPHABET = list(string.ascii_uppercase)
PAGE_SIZE = 100
MAX_RESULTS_THRESHOLD = 5000  # Subdivide if > 5000 results for a prefix

FILING_TYPE_MAP = {
    "UCC1 Initial Financing Statement": "initial",
    "UCC3 Amendment": "amendment",
    "UCC3 Amendment - Secured Party Change": "amendment",
    "UCC3 Amendment - Debtor Change": "amendment",
    "UCC3 Amendment - Collateral Change": "amendment",
    "UCC3 Amendment - Party Information Change": "amendment",
    "UCC3 Continuation": "continuation",
    "UCC3 Termination": "termination",
    "UCC3 Assignment": "assignment",
    "UCC5 Correction Statement": "correction",
    "IRS - Federal Tax Lien": "federal_tax_lien",
    "IRS - Release of Federal Tax Lien": "release",
}

FILING_CATEGORY_MAP = {
    "UCC1 Initial Financing Statement": "ucc",
    "UCC3 Amendment": "ucc",
    "UCC3 Amendment - Secured Party Change": "ucc",
    "UCC3 Amendment - Debtor Change": "ucc",
    "UCC3 Amendment - Collateral Change": "ucc",
    "UCC3 Amendment - Party Information Change": "ucc",
    "UCC3 Continuation": "ucc",
    "UCC3 Termination": "ucc",
    "UCC3 Assignment": "ucc",
    "UCC5 Correction Statement": "ucc",
    "IRS - Federal Tax Lien": "federal_tax_lien",
    "IRS - Release of Federal Tax Lien": "federal_tax_lien",
}


def _parse_date_wi(s: str | None) -> date | None:
    """Parse WI date formats: 'MM/DD/YYYY HH:MM' (search) or ISO 8601 (detail)."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        # Search format: "01/16/2020 10:25"
        if "/" in s:
            dt = datetime.strptime(s.split(" ")[0], "%m/%d/%Y")
        else:
            # Detail format: "2020-01-16T10:25:49.897"
            dt = datetime.fromisoformat(s)
        if dt.year >= 9999:
            return None
        return dt.date()
    except (ValueError, IndexError):
        return None


def parse_search_results(data: dict) -> list[dict]:
    """Parse WI search JSON response into filing dicts.

    Returns list of dicts with: lien_number, lien_guid, filing_type,
    filing_date, lapse_date, lien_status, debtor_name, debtor_type,
    city, state, secured_party_name.

    Note: API returns one row per debtor name variant. Same lienNumber
    may appear multiple times. Caller must dedup by lien_number.
    """
    outer = data.get("data", {})
    if not outer.get("succeeded", False):
        return []

    results = []
    for item in outer.get("data", []):
        lien_number = (item.get("lienNumber") or "").strip()
        if not lien_number:
            continue

        results.append({
            "lien_number": lien_number,
            "lien_guid": item.get("lienGuid", ""),
            "id_lien": item.get("idLien"),
            "filing_type": (item.get("filingType") or "").strip(),
            "filing_date": (item.get("filingDate") or "").strip(),
            "lapse_date": (item.get("lapseDate") or "").strip(),
            "lien_status": (item.get("lienStatus") or "").strip(),
            "debtor_name": (item.get("fullName") or "").strip(),
            "debtor_type": (item.get("debtorType") or "").strip(),
            "city": (item.get("city") or "").strip(),
            "state": (item.get("state") or "").strip(),
            "secured_party_name": (item.get("securedPartyFullName") or "").strip(),
            "secured_party_type": (item.get("securedPartyType") or "").strip(),
        })

    return results


def parse_detail(data: dict) -> dict | None:
    """Parse WI detail JSON response.

    Returns dict with: debtor_name, debtor_type, debtor_address,
    lien_number, filing_type, filing_date, lapse_date, lien_status.
    """
    info = data.get("data")
    if not info or not data.get("succeeded", False):
        return None
    # Detail response has lienNumber directly in data; search response has nested data[]
    if not info.get("lienNumber"):
        return None

    return {
        "lien_number": (info.get("lienNumber") or "").strip(),
        "filing_type": (info.get("filingType") or "").strip(),
        "filing_date": (info.get("filingDate") or "").strip(),
        "lapse_date": info.get("lapseDate"),
        "termination_date": info.get("terminationDate"),
        "lien_status": (info.get("lienStatus") or "").strip(),
        "debtor_name": (info.get("debtorName") or "").strip(),
        "debtor_type": (info.get("debtorType") or "").strip(),
        "debtor_address": (info.get("debtorAddress") or "").strip(),
    }


def _parse_address(address: str) -> dict:
    """Parse WI address format: '9555 S Chicago Rd, Oak Creek, WI, 53154, USA'."""
    if not address or address == "NONE":
        return {}
    parts = [p.strip() for p in address.split(",")]
    result = {}
    if len(parts) >= 1:
        result["street"] = parts[0]
    if len(parts) >= 2:
        result["city"] = parts[1]
    if len(parts) >= 3:
        result["state"] = parts[2]
    if len(parts) >= 4:
        result["zip"] = parts[3]
    return result


def _build_scraped_filing(
    search_info: dict, detail: dict | None = None
) -> ScrapedFiling:
    """Build a ScrapedFiling from search result and optional detail data."""
    lien_number = search_info["lien_number"]
    filing_type_raw = search_info.get("filing_type", "")

    filing_type = FILING_TYPE_MAP.get(filing_type_raw, "initial")
    filing_category = FILING_CATEGORY_MAP.get(filing_type_raw, "ucc")
    filing_date = _parse_date_wi(search_info.get("filing_date"))
    lapse_date = _parse_date_wi(search_info.get("lapse_date"))

    # Status from search results
    status = search_info.get("lien_status", "Active").lower()
    if status == "lapsed":
        status = "lapsed"
    elif status == "terminated":
        status = "terminated"
    else:
        status = "active"

    # Build debtor party
    debtor_name = search_info.get("debtor_name", "")
    if detail and detail.get("debtor_name"):
        debtor_name = detail["debtor_name"]

    debtor_type = search_info.get("debtor_type", "Organization")
    name_type = "individual" if debtor_type == "Individual" else "organization"

    # Build address from detail or search
    address = ScrapedAddress()
    if detail and detail.get("debtor_address"):
        addr = _parse_address(detail["debtor_address"])
        address.line1 = addr.get("street")
        address.city = addr.get("city")
        address.state = addr.get("state")
        address.zip = addr.get("zip")
    elif search_info.get("city"):
        address.city = search_info["city"]
        if search_info.get("state") == "Wisconsin":
            address.state = "WI"

    debtor = ScrapedParty(
        name=debtor_name,
        name_type=name_type,
        organization_name=debtor_name if name_type == "organization" else None,
        address=address,
    )

    # Build secured party
    sp_name = search_info.get("secured_party_name", "")
    sp_type = search_info.get("secured_party_type", "Organization")
    sp_name_type = "individual" if sp_type == "Individual" else "organization"

    secured_party = ScrapedParty(
        name=sp_name,
        name_type=sp_name_type,
        organization_name=sp_name if sp_name_type == "organization" else None,
    )

    raw_data = dict(search_info)
    if detail:
        raw_data["detail"] = detail

    return ScrapedFiling(
        jurisdiction="WI",
        filing_number=lien_number,
        filing_type=filing_type,
        filing_type_detail=filing_type_raw,
        filing_category=filing_category,
        filing_date=filing_date,
        lapse_date=lapse_date,
        status=status,
        debtors=[debtor] if debtor_name else [],
        secured_parties=[secured_party] if sp_name else [],
        source_url=f"{PORTAL_URL}/uccsearch",
        raw_data=raw_data,
    )


@register_scraper
class WisconsinScraper(BaseScraper):
    """Wisconsin UCC scraper — JSON API via DFI portal."""

    jurisdiction = "WI"
    tier = 2
    data_source_type = "json_api"
    rate_limit_seconds = 1.0

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers=HEADERS,
                timeout=60.0,
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _request_json(
        self, method: str, url: str, **kwargs
    ) -> dict | None:
        """Make HTTP request returning JSON with rate limiting and retry."""
        client = await self._get_client()
        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                resp = await client.request(method, url, **kwargs)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning(
                        "[WI] HTTP %d, waiting %ds", e.response.status_code, wait
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error("[WI] HTTP %d for %s", e.response.status_code, url)
                return None
            except httpx.RequestError as e:
                logger.error("[WI] Request error: %s", e)
                return None
        return None

    async def _search(
        self, prefix: str, page: int = 1
    ) -> tuple[list[dict], int]:
        """Search by debtor org name prefix. Returns (results, total_count)."""
        body = {
            "searchMethod": "startsWith",
            "searchType": "debtor",
            "searchValue1": prefix,
            "searchValue2": "",
            "searchValue3": "",
            "isInHouse": False,
            "partyType": False,  # Organization
            "LienStatus": None,
            "dateType": "Filing Date",
            "filingStartDate": None,
            "filingEndDate": None,
            "filingStartTime": "00:00",
            "filingEndTime": "23:59",
            "isAdvanceSearch": False,
            "agricultureLien": None,
            "nonUccFiling": None,
            "lesseeOrLessor": None,
            "consigneeOrConsignor": None,
            "baileeOrBailor": None,
            "sellerOrBuyer": None,
            "licenseeOrLicensor": None,
            "pageNumber": page,
            "pageSize": PAGE_SIZE,
            "city": None,
            "stateCode": None,
            "sortByColName": "",
            "sortByType": "",
        }
        resp = await self._request_json("POST", SEARCH_URL, json=body)
        if not resp:
            return [], 0

        outer = resp.get("data", {})
        if not outer.get("succeeded", False):
            return [], 0

        total_count = outer.get("totalCount", 0)
        total_pages = outer.get("totalPages", 0)
        return parse_search_results(resp), total_count

    async def _get_detail(self, lien_number: str) -> dict | None:
        """Fetch filing detail by lien number."""
        resp = await self._request_json(
            "GET", DETAIL_URL, params={"lienNumber": lien_number}
        )
        if not resp:
            return None
        return parse_detail(resp)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl WI UCC filings via alphabetical prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            queue: list[str] = list(ALPHABET)

            while queue:
                prefix = queue.pop(0)
                logger.info("[WI] Searching prefix '%s'...", prefix)

                results, total_count = await self._search(prefix)
                logger.info(
                    "[WI] Prefix '%s': %d results (of %d total)",
                    prefix, len(results), total_count,
                )

                # Subdivide if too many results
                if total_count > MAX_RESULTS_THRESHOLD and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info(
                        "[WI] Prefix '%s' has %d results, subdividing",
                        prefix, total_count,
                    )
                    continue

                # Process first page — dedup by lien_number
                for r in results:
                    fn = r["lien_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    detail = await self._get_detail(fn)
                    filing = _build_scraped_filing(r, detail)
                    total += 1
                    yield filing

                # Fetch remaining pages
                pages_needed = (total_count + PAGE_SIZE - 1) // PAGE_SIZE
                for page in range(2, pages_needed + 1):
                    page_results, _ = await self._search(prefix, page)
                    for r in page_results:
                        fn = r["lien_number"]
                        if fn in seen:
                            continue
                        seen.add(fn)

                        detail = await self._get_detail(fn)
                        filing = _build_scraped_filing(r, detail)
                        total += 1
                        yield filing

            logger.info("[WI] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the WI UCC API is accessible."""
        try:
            results, total_count = await self._search("TEST", page=1)
            await self.close()
            return total_count >= 0
        except Exception:
            logger.exception("[WI] Health check failed")
            return False
