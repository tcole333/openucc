"""Alabama UCC scraper — simple POST search + GET detail pages.

Data source: arc-sos.state.al.us (free, public, no CAPTCHA)
  Search: POST /cgi/uccname.mbr/output with search={name}&type=ALL
  Detail: GET  /cgi/uccdetail.mbr/detail?ucc={filing_number}&page=name

Search results include debtor name, secured party name, filing type.
Detail pages add: filing date, status, expiration date, full addresses.

Crawl strategy: Alphabetical prefix search (A-Z, AA-ZZ) on debtor name.
Results capped at 25 per query — subdivide if cap hit.
"""

import asyncio
import logging
import re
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

BASE_URL = "https://arc-sos.state.al.us"
DOMAIN = "https://arc-sos.state.al.us"
SEARCH_URL = f"{BASE_URL}/cgi/uccname.mbr/output"
DETAIL_URL = f"{BASE_URL}/cgi/uccdetail.mbr/detail"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}

MAX_RETRIES = 3
ALPHABET = list(string.ascii_uppercase)
MAX_RESULTS_THRESHOLD = 25

FILING_TYPE_MAP = {
    "business": "initial",
    "farm": "initial",
    "state tax": "tax_lien",
    "federal tax": "tax_lien",
    "child support": "child_support_lien",
    "agricultural": "initial",
    "industrial relations": "initial",
    "in lieu": "initial",
    "manufactured home": "initial",
    "utility": "initial",
    "conservation": "initial",
}

FILING_CATEGORY_MAP = {
    "business": "ucc",
    "farm": "ucc",
    "state tax": "state_tax_lien",
    "federal tax": "federal_tax_lien",
    "child support": "child_support_lien",
    "agricultural": "ucc",
    "industrial relations": "ucc",
    "in lieu": "ucc",
    "manufactured home": "ucc",
    "utility": "ucc",
    "conservation": "ucc",
}

STATUS_MAP = {
    "active": "active",
    "lapsed": "lapsed",
    "terminated": "terminated",
}


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the AL scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_al(s: str | None) -> date | None:
    """Parse AL date formats: M-D-YYYY or M-D-YYYY H:MM AM/PM."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    # Clean extra spaces
    s = re.sub(r"\s+", " ", s).strip()
    for fmt in ("%m-%d-%Y %I:%M %p", "%m-%d-%Y"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.year == 9999:
                return None
            return dt.date()
        except ValueError:
            continue
    return None


def _parse_party_info(text: str) -> tuple[str, ScrapedAddress]:
    """Parse AL party info: 'NAME\\nSTREET\\nCITY, ST ZIP'."""
    lines = [line.strip() for line in text.split("|") if line.strip()]
    if not lines:
        return "", ScrapedAddress()

    name = lines[0]
    address = ScrapedAddress()

    if len(lines) >= 3:
        address.line1 = lines[1]
        # Last line: CITY, ST ZIP
        city_state_zip = lines[-1]
        m = re.match(r"^(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", city_state_zip)
        if m:
            address.city = m.group(1).strip()
            address.state = m.group(2)
            address.zip = m.group(3)
        else:
            # Try without zip
            m = re.match(r"^(.+?),\s*([A-Z]{2})\s*$", city_state_zip)
            if m:
                address.city = m.group(1).strip()
                address.state = m.group(2)
    elif len(lines) == 2:
        # Maybe just name + city/state
        city_state_zip = lines[1]
        m = re.match(r"^(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", city_state_zip)
        if m:
            address.city = m.group(1).strip()
            address.state = m.group(2)
            address.zip = m.group(3)

    return name, address


def parse_search_results(html: str) -> list[dict]:
    """Parse AL search results into a list of filing row dicts.

    Each dict: filing_number, debtor_name, secured_party_name, filing_type_raw.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    results: list[dict] = []

    for table in soup.find_all("table"):
        ths = [th.get_text(strip=True) for th in table.find_all("th")]
        if "Number" not in ths or "Debtor" not in ths:
            continue

        for row in table.find_all("tr")[1:]:
            cells = row.find_all("td")
            if len(cells) < 4:
                continue

            filing_number = cells[0].get_text(strip=True)
            debtor_name = cells[1].get_text(strip=True)
            secured_party_name = cells[2].get_text(strip=True)
            filing_type_raw = cells[3].get_text(strip=True)

            if not filing_number:
                continue

            results.append({
                "filing_number": filing_number,
                "debtor_name": debtor_name,
                "secured_party_name": secured_party_name,
                "filing_type_raw": filing_type_raw,
            })

    return results


def parse_filing_detail(html: str) -> dict | None:
    """Parse AL filing detail page into a dict with all filing info."""
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    detail: dict = {}

    for table in soup.find_all("table"):
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue

            label = cells[0].get_text(strip=True)
            value = cells[1].get_text(separator="|", strip=True)

            if label == "Filing Type":
                detail["filing_type_raw"] = value
            elif label == "Original Filing Date/Time":
                detail["filing_date"] = value
            elif label == "Status":
                detail["status"] = value
            elif label == "Expiration Date":
                detail["expiration_date"] = value
            elif label == "Debtor Information":
                detail["debtor_info"] = value
            elif label == "Secured Party Information":
                detail["secured_party_info"] = value

    if not detail:
        return None
    return detail


def _build_scraped_filing(
    search_info: dict, detail: dict | None = None
) -> ScrapedFiling:
    """Build a ScrapedFiling from search results and optional detail data."""
    filing_number = search_info["filing_number"]
    filing_type_raw = (
        detail.get("filing_type_raw") if detail else search_info.get("filing_type_raw", "")
    ) or ""

    filing_type = FILING_TYPE_MAP.get(filing_type_raw.lower(), "initial")
    filing_category = FILING_CATEGORY_MAP.get(filing_type_raw.lower(), "ucc")

    filing_date = None
    lapse_date = None
    status = "active"

    if detail:
        filing_date = _parse_date_al(detail.get("filing_date"))
        lapse_date = _parse_date_al(detail.get("expiration_date"))
        raw_status = (detail.get("status") or "").lower()
        status = STATUS_MAP.get(raw_status, "active")

    # Build parties
    debtors: list[ScrapedParty] = []
    secured_parties: list[ScrapedParty] = []

    if detail and detail.get("debtor_info"):
        name, address = _parse_party_info(detail["debtor_info"])
        if name:
            debtors.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=address,
            ))
    elif search_info.get("debtor_name"):
        name = search_info["debtor_name"]
        debtors.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
        ))

    if detail and detail.get("secured_party_info"):
        name, address = _parse_party_info(detail["secured_party_info"])
        if name:
            secured_parties.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=address,
            ))
    elif search_info.get("secured_party_name"):
        name = search_info["secured_party_name"]
        secured_parties.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
        ))

    raw_data = dict(search_info)
    if detail:
        raw_data["detail"] = detail

    return ScrapedFiling(
        jurisdiction="AL",
        filing_number=filing_number,
        filing_type=filing_type,
        filing_type_detail=filing_type_raw,
        filing_category=filing_category,
        filing_date=filing_date,
        lapse_date=lapse_date,
        status=status,
        debtors=debtors,
        secured_parties=secured_parties,
        source_url=f"{DETAIL_URL}?ucc={filing_number}&page=name",
        raw_data=raw_data,
    )


@register_scraper
class AlabamaScraper(BaseScraper):
    """Alabama UCC scraper — simple POST search + detail pages."""

    jurisdiction = "AL"
    tier = 2
    data_source_type = "web_scrape"
    rate_limit_seconds = 2.0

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

    async def _request(
        self,
        url: str,
        *,
        method: str = "GET",
        data: dict | None = None,
    ) -> str | None:
        """Make request with rate limiting and retry."""
        client = await self._get_client()
        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                if method == "POST" and data:
                    resp = await client.post(url, data=data)
                else:
                    resp = await client.get(url)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning(
                        "[AL] HTTP %d, waiting %ds", e.response.status_code, wait
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error("[AL] HTTP %d for %s", e.response.status_code, url)
                return None
            except httpx.RequestError as e:
                logger.error("[AL] Request error: %s", e)
                return None
        return None

    async def _search(self, prefix: str) -> list[dict]:
        """Search by debtor name prefix."""
        html = await self._request(
            SEARCH_URL, method="POST", data={"search": prefix, "type": "ALL"}
        )
        if not html:
            return []
        return parse_search_results(html)

    async def _get_detail(self, filing_number: str) -> dict | None:
        """Fetch filing detail page."""
        html = await self._request(
            f"{DETAIL_URL}?ucc={filing_number}&page=name"
        )
        if not html:
            return None
        return parse_filing_detail(html)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl AL UCC filings via alphabetical prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            queue: list[str] = list(ALPHABET)

            while queue:
                prefix = queue.pop(0)
                logger.info("[AL] Searching prefix '%s'...", prefix)

                results = await self._search(prefix)
                logger.info("[AL] Prefix '%s': %d results", prefix, len(results))

                if len(results) >= MAX_RESULTS_THRESHOLD and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info("[AL] Prefix '%s' hit cap, subdividing", prefix)
                    continue

                for r in results:
                    fn = r["filing_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    detail = await self._get_detail(fn)
                    filing = _build_scraped_filing(r, detail)
                    total += 1
                    yield filing

            logger.info("[AL] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the AL UCC portal is accessible."""
        try:
            client = await self._get_client()
            resp = await client.get(f"{BASE_URL}/CGI/UCCNAME.MBR/INPUT")
            await self.close()
            return resp.status_code == 200 and "UCC" in resp.text
        except Exception:
            logger.exception("[AL] Health check failed")
            return False
