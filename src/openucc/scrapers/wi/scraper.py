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
DIGITS = list(string.digits)
PREFIX_SEEDS = DIGITS + ALPHABET
PAGE_SIZE = 100
MAX_RESULTS_THRESHOLD = 5000  # Subdivide if > 5000 results for a prefix
MAX_PREFIX_LENGTH = 4
REQUEST_RATE_LIMIT_KEY = DOMAIN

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


COUNTRY_TOKENS = {
    "US",
    "USA",
    "UNITED STATES",
    "UNITED STATES OF AMERICA",
}


class WisconsinRequestError(RuntimeError):
    """Raised when WI search requests fail after retry/backoff."""


def _parse_date_wi(s: str | None) -> date | None:
    """Parse WI date formats: 'MM/DD/YYYY HH:MM' (search) or ISO 8601 (detail)."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        # Search format: "01/16/2020 10:25"
        dt = datetime.strptime(s.split(" ")[0], "%m/%d/%Y") if "/" in s else datetime.fromisoformat(s)
        if dt.year >= 9999:
            return None
        return dt.date()
    except (ValueError, IndexError):
        return None


def _search_envelope(data: dict | None) -> dict | None:
    if not isinstance(data, dict):
        return None
    outer = data.get("data")
    if not isinstance(outer, dict):
        return None
    return outer


def parse_search_results(data: dict) -> list[dict]:
    """Parse WI search JSON response into filing dicts.

    Returns list of dicts with: lien_number, lien_guid, filing_type,
    filing_date, lapse_date, lien_status, debtor_name, debtor_type,
    city, state, secured_party_name.

    Note: API returns one row per debtor name variant. Same lienNumber
    may appear multiple times. Caller must dedup by lien_number.
    """
    outer = _search_envelope(data)
    if not outer:
        return []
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
    info = data.get("data") if isinstance(data, dict) else None
    if not isinstance(info, dict) or not data.get("succeeded", False):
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


def _parse_address(address: str | None) -> dict:
    """Parse WI address formats with optional extra address segments.

    Examples:
    - "9555 S Chicago Rd, Oak Creek, WI, 53154, USA"
    - "Eau Galle, WI, 54737, USA"
    - "C/O DAVID WEISS, GENERAL CAPITAL MANAGEMENT INC., 6938 NORTH SANTA MONICA BLVD, FOX POINT, WI, 53217, USA"
    """
    if not address or address == "NONE":
        return {}
    parts = [p.strip() for p in address.split(",") if p and p.strip()]
    if not parts:
        return {}

    if parts and parts[-1].upper() in COUNTRY_TOKENS:
        parts = parts[:-1]

    result = {}

    if len(parts) >= 3:
        result["city"] = parts[-3]
        result["state"] = parts[-2]
        result["zip"] = parts[-1]
        address_parts = parts[:-3]
    else:
        address_parts = parts

    if len(address_parts) == 1:
        result["street"] = address_parts[0]
    elif len(address_parts) == 2:
        result["street"] = address_parts[0]
        result["line2"] = address_parts[1]
    elif len(address_parts) >= 3:
        result["street"] = address_parts[-1]
        result["line2"] = ", ".join(address_parts[:-1])

    return result


def _normalize_name_type(
    debtor_type: str | None,
    *,
    search_mode: str | None = None,
) -> str:
    if debtor_type == "Individual":
        return "individual"
    if debtor_type == "Organization":
        return "organization"
    if search_mode == "individual":
        return "individual"
    return "organization"


def _build_scraped_filing(
    search_info: dict,
    detail: dict | None = None,
    *,
    debtor_search_mode: str | None = None,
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

    debtor_type = detail.get("debtor_type") if detail else search_info.get("debtor_type")
    name_type = _normalize_name_type(
        debtor_type,
        search_mode=debtor_search_mode,
    )

    # Build address from detail or search
    address = ScrapedAddress()
    if detail and detail.get("debtor_address"):
        addr = _parse_address(detail["debtor_address"])
        address.line1 = addr.get("street")
        address.line2 = addr.get("line2")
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

    raw_data = {
        "filing": {
            "search": dict(search_info),
            "detail": detail,
        },
        "debtors": [],
        "secured_parties": [],
        "collateral": [],
        "history": [],
    }
    if debtor_name:
        raw_data["debtors"].append({
            "search_name": search_info.get("debtor_name"),
            "search_type": search_info.get("debtor_type"),
            "detail_name": detail.get("debtor_name") if detail else None,
            "detail_type": detail.get("debtor_type") if detail else None,
            "detail_address": detail.get("debtor_address") if detail else None,
        })
    if sp_name:
        raw_data["secured_parties"].append({
            "search_name": sp_name,
            "search_type": sp_type,
        })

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
    implementation_status = "validated"
    coverage_level = "full"
    coverage_notes = (
        "JSON API supports paginated organization and individual debtor prefix "
        "search with detail hydration."
    )
    supports_individual_debtors = True
    enumeration_strategy = "prefix"
    validation_level = "end_to_end"
    batch_commit_size = 1000
    request_rate_limit_seconds = 0.15
    request_rate_limit_backoff_floor_seconds = 0.25
    request_rate_limit_backoff_step_seconds = 0.05
    request_rate_limit_backoff_max_seconds = 0.75
    detail_batch_size = 50

    def __init__(self, *, max_filings: int | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self.max_filings = max_filings
        self._request_interval = self.request_rate_limit_seconds
        self._request_interval_lock = asyncio.Lock()
        rate_limiter.set_interval(REQUEST_RATE_LIMIT_KEY, self._request_interval)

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
        self,
        method: str,
        url: str,
        *,
        required: bool = False,
        **kwargs,
    ) -> dict | None:
        """Make HTTP request returning JSON with rate limiting and retry."""
        client = await self._get_client()
        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(REQUEST_RATE_LIMIT_KEY)
            try:
                resp = await client.request(method, url, **kwargs)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (403, 429, 503) and retry < MAX_RETRIES:
                    interval = await self._increase_request_interval(
                        minimum=self.request_rate_limit_backoff_floor_seconds,
                    )
                    base_wait = 10 if e.response.status_code == 403 else 5
                    wait = (2**retry) * base_wait
                    logger.warning(
                        "[WI] HTTP %d for %s, slowing WI interval to %.2fs and retrying in %ss",
                        e.response.status_code,
                        url,
                        interval,
                        wait,
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error("[WI] HTTP %d for %s", e.response.status_code, url)
                if required:
                    raise WisconsinRequestError(
                        f"WI request failed with HTTP {e.response.status_code} for {url}"
                    ) from e
                return None
            except httpx.RequestError as e:
                if retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning("[WI] Request error for %s, retrying in %ss: %s", url, wait, e)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[WI] Request error: %s", e)
                if required:
                    raise WisconsinRequestError(f"WI request failed for {url}: {e}") from e
                return None
        return None

    async def _increase_request_interval(self, *, minimum: float) -> float:
        async with self._request_interval_lock:
            next_interval = max(
                minimum,
                self._request_interval + self.request_rate_limit_backoff_step_seconds,
            )
            self._request_interval = min(
                self.request_rate_limit_backoff_max_seconds,
                next_interval,
            )
            rate_limiter.set_interval(REQUEST_RATE_LIMIT_KEY, self._request_interval)
            return self._request_interval

    async def _search(
        self,
        prefix: str,
        *,
        page: int = 1,
        individual: bool = False,
    ) -> tuple[list[dict], int]:
        """Search by debtor prefix. Returns (results, total_count)."""
        body = {
            "searchMethod": "startsWith",
            "searchType": "debtor",
            "searchValue1": prefix,
            "searchValue2": "",
            "searchValue3": "",
            "isInHouse": False,
            "partyType": individual,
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
        mode_label = "individual" if individual else "organization"
        for retry in range(MAX_RETRIES + 1):
            resp = await self._request_json(
                "POST",
                SEARCH_URL,
                required=True,
                json=body,
            )
            if not resp:
                return [], 0

            outer = _search_envelope(resp)
            if outer is not None:
                if not outer.get("succeeded", False):
                    return [], 0
                total_count = int(outer.get("totalCount") or 0)
                return parse_search_results(resp), total_count

            if retry < MAX_RETRIES:
                wait = (2**retry) * 2
                logger.warning(
                    "[WI] Malformed search response for prefix '%s' page %s (%s), retrying in %ss",
                    prefix,
                    page,
                    mode_label,
                    wait,
                )
                await asyncio.sleep(wait)
                continue

            logger.error(
                "[WI] Malformed search response for prefix '%s' page %s (%s)",
                prefix,
                page,
                mode_label,
            )
            raise WisconsinRequestError(
                f"Malformed WI search response for prefix {prefix!r} page {page} ({mode_label})"
            )

        return [], 0

    async def _iter_prefix_queries(self) -> AsyncIterator[tuple[str, bool]]:
        queue: list[tuple[str, bool]] = [
            *[(seed, False) for seed in PREFIX_SEEDS],
            *[(seed, True) for seed in PREFIX_SEEDS],
        ]

        while queue:
            prefix, individual = queue.pop(0)
            results, total_count = await self._search(prefix, individual=individual)
            mode_label = "individual" if individual else "organization"
            logger.info(
                "[WI] Prefix '%s' (%s): %d results (of %d total)",
                prefix,
                mode_label,
                len(results),
                total_count,
            )

            if total_count > MAX_RESULTS_THRESHOLD and len(prefix) < MAX_PREFIX_LENGTH:
                children = [(prefix + seed, individual) for seed in PREFIX_SEEDS]
                queue = children + queue
                logger.info(
                    "[WI] Prefix '%s' (%s) has %d results, subdividing",
                    prefix,
                    mode_label,
                    total_count,
                )
                continue

            yield prefix, individual

    async def _iter_search_results_for_query(
        self,
        prefix: str,
        *,
        individual: bool,
    ) -> AsyncIterator[dict]:
        results, total_count = await self._search(prefix, individual=individual)
        for result in results:
            yield result

        pages_needed = (total_count + PAGE_SIZE - 1) // PAGE_SIZE
        for page in range(2, pages_needed + 1):
            page_results, _ = await self._search(prefix, page=page, individual=individual)
            for result in page_results:
                yield result

    async def _get_detail(self, lien_number: str) -> dict | None:
        """Fetch filing detail by lien number."""
        resp = await self._request_json(
            "GET",
            DETAIL_URL,
            params={"lienNumber": lien_number},
        )
        if not resp:
            return None
        return parse_detail(resp)

    async def _hydrate_filing(
        self,
        result: dict,
        *,
        individual: bool,
    ) -> ScrapedFiling:
        detail = await self._get_detail(result["lien_number"])
        return _build_scraped_filing(
            result,
            detail,
            debtor_search_mode="individual" if individual else "organization",
        )

    async def _hydrate_batch(
        self,
        batch: list[tuple[dict, bool]],
    ) -> list[ScrapedFiling]:
        tasks = [
            asyncio.create_task(self._hydrate_filing(result, individual=individual))
            for result, individual in batch
        ]
        filings: list[ScrapedFiling] = []
        try:
            for task in asyncio.as_completed(tasks):
                filings.append(await task)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        return filings

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl WI UCC filings via debtor prefix search."""
        seen: set[str] = set()
        total = 0
        batch: list[tuple[dict, bool]] = []

        try:
            async for prefix, individual in self._iter_prefix_queries():
                async for result in self._iter_search_results_for_query(prefix, individual=individual):
                    lien_number = result["lien_number"]
                    if lien_number in seen:
                        continue
                    seen.add(lien_number)
                    batch.append((result, individual))

                    batch_limit = self.detail_batch_size
                    if self.max_filings is not None:
                        remaining = self.max_filings - total
                        if remaining <= 0:
                            logger.info("[WI] Reached max_filings=%s", f"{self.max_filings:,}")
                            return
                        batch_limit = min(batch_limit, remaining)

                    if len(batch) < batch_limit:
                        continue

                    filings = await self._hydrate_batch(batch)
                    batch = []
                    for filing in filings:
                        total += 1
                        yield filing
                        if self.max_filings is not None and total >= self.max_filings:
                            logger.info("[WI] Reached max_filings=%s", f"{self.max_filings:,}")
                            return

            if batch:
                filings = await self._hydrate_batch(batch)
                for filing in filings:
                    total += 1
                    yield filing

                    if self.max_filings is not None and total >= self.max_filings:
                        logger.info("[WI] Reached max_filings=%s", f"{self.max_filings:,}")
                        return

            logger.info("[WI] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the WI UCC API is accessible."""
        try:
            _, total_count = await self._search("TEST", page=1)
            _, individual_total = await self._search("JOHN", page=1, individual=True)
            await self.close()
            return total_count >= 0 and individual_total >= 0
        except Exception:
            logger.exception("[WI] Health check failed")
            return False
