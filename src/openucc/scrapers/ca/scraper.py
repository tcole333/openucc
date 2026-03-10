"""California UCC scraper — REST API via Azure API Management.

Data source: calico.sos.ca.gov/cbc/v1 (requires API key)
  Server status: GET /api/ServerStatus
  Entity search:  GET /api/BusinessEntityKeywordSearch
  UCC debtor search: GET /api/UCCDebtorSearch        (placeholder path)
  UCC filing detail:  GET /api/UCCFilingDetail        (placeholder path)

Authentication: Ocp-Apim-Subscription-Key header.
API key has been requested but not yet received — the scraper is structurally
complete but parsing will need adjustment once real responses are observed.

Crawl strategy: Alphabetical prefix search (0-9, A-Z), deduplicated by filing_number.
"""

import asyncio
import logging
import string
from collections.abc import AsyncIterator
from datetime import date

import httpx

from openucc.config import settings
from openucc.scrapers.base import BaseScraper
from openucc.scrapers.rate_limiter import rate_limiter
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://calico.sos.ca.gov/cbc/v1"
DOMAIN = "https://calico.sos.ca.gov"

# Confirmed endpoints
ENDPOINT_SERVER_STATUS = "/api/ServerStatus"
ENDPOINT_ENTITY_SEARCH = "/api/BusinessEntityKeywordSearch"

# UCC endpoints — placeholder paths based on documented capabilities.
# TODO: Update with actual paths once API key is received.
ENDPOINT_UCC_DEBTOR_SEARCH = "/api/UCCDebtorSearch"
ENDPOINT_UCC_FILING_DETAIL = "/api/UCCFilingDetail"

MAX_RESULTS_PER_QUERY = 150
MAX_RETRIES = 3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def _parse_date_ca(s: str | None) -> date | None:
    """Parse CA date — expects ISO 8601 from REST API (YYYY-MM-DD or with time)."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None

    # Strip time component if present
    if "T" in s:
        s = s[:10]

    # YYYY-MM-DD
    if len(s) == 10 and s[4] == "-":
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None

    # MM/DD/YYYY fallback
    if "/" in s:
        parts = s.split("/")
        if len(parts) == 3:
            try:
                return date(int(parts[2]), int(parts[0]), int(parts[1]))
            except (ValueError, IndexError):
                return None

    return None


def _parse_search_results(data: dict) -> list[dict]:
    """Parse UCC debtor search response into filing stub dicts.

    Expected response format (placeholder — will be updated with real API):
    {
        "Results": [
            {
                "FilingNumber": "...",
                "FilingDate": "YYYY-MM-DD",
                "LapseDate": "YYYY-MM-DD",
                "FilingType": "...",
                "Status": "...",
                "DebtorName": "...",
                "SecuredPartyName": "...",
            },
            ...
        ]
    }
    """
    results = data.get("Results", [])
    if not isinstance(results, list):
        return []
    return [r for r in results if isinstance(r, dict) and r.get("FilingNumber")]


def _parse_detail(data: dict) -> ScrapedFiling | None:
    """Parse filing detail response into a ScrapedFiling.

    Expected response format (placeholder — will be updated with real API):
    {
        "FilingNumber": "...",
        "FilingDate": "YYYY-MM-DD",
        "LapseDate": "YYYY-MM-DD",
        "FilingType": "UCC-1",
        "Status": "Active",
        "Debtors": [{"Name": "...", "Address": "...", "City": "...", "State": "...", "Zip": "..."}],
        "SecuredParties": [{"Name": "...", "Address": "...", "City": "...", "State": "...", "Zip": "..."}],
    }
    """
    filing_number = data.get("FilingNumber")
    if not filing_number:
        return None

    filing_type_raw = (data.get("FilingType") or "").strip()
    filing_type = _normalize_filing_type(filing_type_raw)

    debtors = []
    for d in data.get("Debtors", []):
        if not isinstance(d, dict):
            continue
        name = (d.get("Name") or "").strip()
        if not name:
            continue
        debtors.append(
            ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=ScrapedAddress(
                    line1=d.get("Address"),
                    city=d.get("City"),
                    state=d.get("State"),
                    zip=d.get("Zip"),
                ),
            )
        )

    secured = []
    for sp in data.get("SecuredParties", []):
        if not isinstance(sp, dict):
            continue
        name = (sp.get("Name") or "").strip()
        if not name:
            continue
        secured.append(
            ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=ScrapedAddress(
                    line1=sp.get("Address"),
                    city=sp.get("City"),
                    state=sp.get("State"),
                    zip=sp.get("Zip"),
                ),
            )
        )

    return ScrapedFiling(
        jurisdiction="CA",
        filing_number=filing_number,
        filing_type=filing_type,
        filing_type_detail=filing_type_raw,
        filing_category="ucc",
        filing_date=_parse_date_ca(data.get("FilingDate")),
        lapse_date=_parse_date_ca(data.get("LapseDate")),
        status=(data.get("Status") or "active").lower(),
        source_url="https://calico.sos.ca.gov",
        raw_data=data,
        debtors=debtors,
        secured_parties=secured,
    )


FILING_TYPE_MAP = {
    "ucc-1": "initial",
    "ucc1": "initial",
    "initial": "initial",
    "financing statement": "initial",
    "ucc-3": "amendment",
    "ucc3": "amendment",
    "amendment": "amendment",
    "continuation": "continuation",
    "termination": "termination",
    "assignment": "assignment",
    "correction": "correction",
}


def _normalize_filing_type(raw: str) -> str:
    """Normalize filing type string to standard values."""
    return FILING_TYPE_MAP.get(raw.lower().strip(), raw.lower().strip())


@register_scraper
class CaliforniaScraper(BaseScraper):
    """California UCC scraper — REST API with Azure API Management auth."""

    jurisdiction = "CA"
    tier = 1
    data_source_type = "rest_api"
    implementation_status = "blocked"
    coverage_level = "partial"
    coverage_notes = (
        "UCC endpoints and payload contracts are placeholders pending live API access "
        "and captured fixtures."
    )
    enumeration_strategy = "prefix"
    rate_limit_seconds = 2.0

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    def _get_api_key(self) -> str | None:
        key = settings.ca_api_key
        if not key:
            logger.warning("[CA] No API key configured (set OPENUCC_CA_API_KEY)")
        return key

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers = dict(HEADERS)
            api_key = self._get_api_key()
            if api_key:
                headers["Ocp-Apim-Subscription-Key"] = api_key
            self._client = httpx.AsyncClient(headers=headers, timeout=30.0)
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _request(self, url: str) -> dict | None:
        """Make API request with rate limiting and retry on 429/503."""
        client = await self._get_client()

        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                status = e.response.status_code
                if status in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning("[CA] HTTP %d on %s, waiting %ds (retry %d)", status, url, wait, retry + 1)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[CA] HTTP %d for %s", status, url)
                return None
            except httpx.RequestError as e:
                logger.error("[CA] Request error for %s: %s", url, e)
                return None

        return None

    async def _search_debtors(self, prefix: str) -> list[dict]:
        """Search UCC filings by debtor name prefix."""
        url = f"{BASE_URL}{ENDPOINT_UCC_DEBTOR_SEARCH}?debtorName={prefix}&maxResults={MAX_RESULTS_PER_QUERY}"
        data = await self._request(url)
        if not data:
            return []
        return _parse_search_results(data)

    async def _get_detail(self, filing_number: str) -> dict | None:
        """Get full filing detail by filing number."""
        url = f"{BASE_URL}{ENDPOINT_UCC_FILING_DETAIL}?filingNumber={filing_number}"
        return await self._request(url)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl CA UCC filings via alphabetical prefix search."""
        api_key = self._get_api_key()
        if not api_key:
            logger.error("[CA] Cannot scrape without API key. Set OPENUCC_CA_API_KEY.")
            return

        seen_filing_numbers: set[str] = set()
        prefixes = list(string.digits) + list(string.ascii_uppercase)

        try:
            for prefix in prefixes:
                logger.info("[CA] Searching prefix '%s'...", prefix)
                stubs = await self._search_debtors(prefix)
                logger.info("[CA] Prefix '%s': %d results", prefix, len(stubs))

                for stub in stubs:
                    filing_number = stub.get("FilingNumber", "")
                    if not filing_number or filing_number in seen_filing_numbers:
                        continue
                    seen_filing_numbers.add(filing_number)

                    detail = await self._get_detail(filing_number)
                    if detail:
                        filing = _parse_detail(detail)
                        if filing:
                            yield filing
                    else:
                        # Fall back to stub data if detail fails
                        filing = _parse_detail(stub)
                        if filing:
                            yield filing

            logger.info("[CA] Crawl complete: %d unique filings", len(seen_filing_numbers))
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check API accessibility via ServerStatus endpoint."""
        try:
            url = f"{BASE_URL}{ENDPOINT_SERVER_STATUS}"
            data = await self._request(url)
            await self.close()
            return data is not None
        except Exception:
            logger.exception("[CA] Health check failed")
            return False
