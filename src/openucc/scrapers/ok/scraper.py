"""Oklahoma UCC scraper — JSON API via okcc.online (Oklahoma County Clerk).

Data source: okcc.online (free, public, no CAPTCHA, no login)
  Search: POST /Mobile/Search/ajax/FetchDocuments.php (JSON)
  Detail: POST /ajax/FetchDetails.php (JSON)

Oklahoma routes UCC filings through the County Clerk, not the SOS.
The SOS (sos.ok.gov/cfs) only handles agricultural liens.

Search results include debtor name, secured party name, doc type, date, collateral.
Detail pages add: all parties (search shows only first), full collateral text,
cross-referenced filing numbers.

Crawl strategy: Alphabetical prefix search (A-Z) on debtor name with "starts" mode.
Results paginated (up to 100 per page). Subdivide if total pages exceed threshold.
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
    ScrapedCollateral,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://www.okcc.online"
DOMAIN = "https://www.okcc.online"
SEARCH_URL = f"{BASE_URL}/Mobile/Search/ajax/FetchDocuments.php"
DETAIL_URL = f"{BASE_URL}/ajax/FetchDetails.php"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
}

MAX_RETRIES = 3
ALPHABET = list(string.ascii_uppercase)
RESULTS_PER_PAGE = 100
MAX_PAGES_THRESHOLD = 20  # Subdivide if > 20 pages (2000+ results)

DOC_TYPE_MAP = {
    "UC1": "initial",
    "AM1": "amendment",
    "CN1": "continuation",
    "TWF": "termination",
    "ASM": "assignment",
    "CST": "correction",
    "SUB": "initial",
    "PFT": "initial",
    "BOS": "initial",
    "TL1": "federal_tax_lien",
    "RT1": "release",
    "RT4": "release",
    "WTL": "release",
    "UTL": "initial",
    "UTA": "amendment",
    "UTC": "continuation",
    "UTS": "assignment",
}

DOC_CATEGORY_MAP = {
    "UC1": "ucc",
    "AM1": "ucc",
    "CN1": "ucc",
    "TWF": "ucc",
    "ASM": "ucc",
    "CST": "ucc",
    "SUB": "ucc",
    "PFT": "ucc",
    "BOS": "ucc",
    "TL1": "federal_tax_lien",
    "RT1": "federal_tax_lien",
    "RT4": "federal_tax_lien",
    "WTL": "federal_tax_lien",
    "UTL": "ucc",
    "UTA": "ucc",
    "UTC": "ucc",
    "UTS": "ucc",
}


def _parse_date_ok(s: str | None) -> date | None:
    """Parse OK date format: MM/DD/YYYY."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        dt = datetime.strptime(s, "%m/%d/%Y")
        if dt.year == 9999:
            return None
        return dt.date()
    except ValueError:
        return None


def parse_search_results(data: dict) -> list[dict]:
    """Parse OK search JSON response into filing dicts.

    Returns list of dicts with: instrument_number, did, doc_type, date,
    debtor_name, secured_party_name, collateral, ref_numbers.
    """
    if data.get("err") != 1:
        return []

    results = []
    for item in data.get("data", []):
        doc_type = (item.get("dtype") or "").strip()
        instrument = (item.get("docno") or "").strip()
        if not instrument:
            continue

        ref_numbers = []
        for ref_group in item.get("ref", []):
            if isinstance(ref_group, dict):
                for ref_arr in ref_group.get("ref_array", []):
                    if isinstance(ref_arr, dict):
                        for ref_num in ref_arr.get("ref", []):
                            if ref_num:
                                ref_numbers.append(str(ref_num).strip())

        results.append({
            "instrument_number": instrument,
            "did": item.get("did", ""),
            "doc_type": doc_type,
            "rec_date": (item.get("recdate") or "").strip(),
            "debtor_name": (item.get("grantor") or "").strip(),
            "secured_party_name": (item.get("grantee") or "").strip(),
            "collateral": (item.get("collat") or "").strip(),
            "ref_numbers": ref_numbers,
        })

    return results


def parse_detail(data: dict) -> dict | None:
    """Parse OK detail JSON response.

    Returns dict with: parties (all roles), full collateral, ref_numbers.
    """
    if data.get("err") != 1:
        return None

    docs = data.get("docs", [])
    if not docs:
        return None

    doc = docs[0]
    debtors = []
    secured_parties = []
    for ent in doc.get("ents", []):
        name = (ent.get("name") or "").strip()
        role = ent.get("role", "")
        if not name:
            continue
        if role == "1":
            debtors.append(name)
        elif role == "2":
            secured_parties.append(name)

    ref_numbers = []
    for ref_item in doc.get("ref_array", []):
        if isinstance(ref_item, dict):
            ref_obj = ref_item.get("ref", {})
            if isinstance(ref_obj, dict):
                ref_num = ref_obj.get("0", "")
                if ref_num:
                    ref_numbers.append(str(ref_num).strip())

    return {
        "doc_type": (doc.get("dtype") or "").strip(),
        "rec_date": (doc.get("recdate") or "").strip(),
        "collateral": (doc.get("collat") or "").strip(),
        "debtors": debtors,
        "secured_parties": secured_parties,
        "ref_numbers": ref_numbers,
    }


def _build_scraped_filing(
    search_info: dict, detail: dict | None = None
) -> ScrapedFiling:
    """Build a ScrapedFiling from search result and optional detail data."""
    instrument = search_info["instrument_number"]
    doc_type = (
        detail.get("doc_type") if detail else search_info.get("doc_type", "")
    ) or ""

    filing_type = DOC_TYPE_MAP.get(doc_type, "initial")
    filing_category = DOC_CATEGORY_MAP.get(doc_type, "ucc")
    filing_date = _parse_date_ok(
        detail.get("rec_date") if detail else search_info.get("rec_date")
    )

    # Build parties from detail (all parties) or search (first only)
    debtors: list[ScrapedParty] = []
    secured_parties: list[ScrapedParty] = []

    if detail and detail.get("debtors"):
        for name in detail["debtors"]:
            debtors.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
            ))
    elif search_info.get("debtor_name"):
        name = search_info["debtor_name"]
        debtors.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
        ))

    if detail and detail.get("secured_parties"):
        for name in detail["secured_parties"]:
            secured_parties.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
            ))
    elif search_info.get("secured_party_name"):
        name = search_info["secured_party_name"]
        secured_parties.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
        ))

    # Original filing number from cross-references
    ref_numbers = (
        detail.get("ref_numbers") if detail else search_info.get("ref_numbers")
    ) or []
    original_filing_number = ref_numbers[0] if ref_numbers else None

    collateral_text = (
        detail.get("collateral") if detail else search_info.get("collateral")
    ) or ""

    raw_data = dict(search_info)
    if detail:
        raw_data["detail"] = detail

    collateral = [ScrapedCollateral(description=collateral_text)] if collateral_text else []

    return ScrapedFiling(
        jurisdiction="OK",
        filing_number=instrument,
        filing_type=filing_type,
        filing_type_detail=doc_type,
        filing_category=filing_category,
        filing_date=filing_date,
        status="active",
        original_filing_number=original_filing_number,
        debtors=debtors,
        secured_parties=secured_parties,
        collateral=collateral,
        source_url=f"{BASE_URL}/#UCC-Name",
        raw_data=raw_data,
    )


@register_scraper
class OklahomaScraper(BaseScraper):
    """Oklahoma UCC scraper — JSON API via County Clerk portal."""

    jurisdiction = "OK"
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
        self, url: str, data: dict
    ) -> dict | None:
        """Make POST request returning JSON with rate limiting and retry."""
        client = await self._get_client()
        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                resp = await client.post(url, data=data)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning(
                        "[OK] HTTP %d, waiting %ds", e.response.status_code, wait
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error("[OK] HTTP %d for %s", e.response.status_code, url)
                return None
            except httpx.RequestError as e:
                logger.error("[OK] Request error: %s", e)
                return None
        return None

    async def _search(self, prefix: str, page: int = 1) -> tuple[list[dict], int]:
        """Search by debtor name prefix. Returns (results, total_pages)."""
        data = {
            "t": "ucc",
            "p": str(page),
            "partySelector": "debtor",
            "rodGrantorTxt": prefix,
            "entityrad": "starts",
            "rodResultLimiter": str(RESULTS_PER_PAGE),
            "rodDateFromTxt": "",
            "rodToDateTxt": "",
            "rodDocTypeTxt": "",
            "rodInstTxt": "",
            "sb": "daterec",
            "sd": "desc",
        }
        resp = await self._request_json(SEARCH_URL, data)
        if not resp or resp.get("err") != 1:
            return [], 0
        total_pages = resp.get("count", 0)
        return parse_search_results(resp), total_pages

    async def _get_detail(self, did: str) -> dict | None:
        """Fetch filing detail by document ID."""
        data = {"did": did, "t": "ucc"}
        resp = await self._request_json(DETAIL_URL, data)
        if not resp:
            return None
        return parse_detail(resp)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl OK UCC filings via alphabetical prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            queue: list[str] = list(ALPHABET)

            while queue:
                prefix = queue.pop(0)
                logger.info("[OK] Searching prefix '%s'...", prefix)

                results, total_pages = await self._search(prefix)
                logger.info(
                    "[OK] Prefix '%s': %d results, %d pages",
                    prefix, len(results), total_pages,
                )

                # Subdivide if too many pages
                if total_pages > MAX_PAGES_THRESHOLD and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info("[OK] Prefix '%s' has %d pages, subdividing", prefix, total_pages)
                    continue

                # Process first page results
                for r in results:
                    fn = r["instrument_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    detail = await self._get_detail(r["did"])
                    filing = _build_scraped_filing(r, detail)
                    total += 1
                    yield filing

                # Fetch remaining pages
                for page in range(2, total_pages + 1):
                    page_results, _ = await self._search(prefix, page)
                    for r in page_results:
                        fn = r["instrument_number"]
                        if fn in seen:
                            continue
                        seen.add(fn)

                        detail = await self._get_detail(r["did"])
                        filing = _build_scraped_filing(r, detail)
                        total += 1
                        yield filing

            logger.info("[OK] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the OK UCC portal is accessible."""
        try:
            client = await self._get_client()
            resp = await client.get(BASE_URL)
            await self.close()
            return resp.status_code == 200 and "Oklahoma" in resp.text
        except Exception:
            logger.exception("[OK] Health check failed")
            return False
