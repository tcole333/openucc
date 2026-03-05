"""Rhode Island UCC scraper — GET-based search, no CAPTCHA, no anti-bot.

Data source: business.sos.ri.gov/CorpWeb/UCCSearch (free, public)
  Search: GET UCCSearchResults.aspx with query parameters (no ViewState needed)
  Detail: GET UCCFilingHistory.aspx?UCC1={id} (requires session from search)

Requires ASP.NET session cookie established by first loading the search page.
Search results include debtor/SP name, filing info, city, state.
All results returned in one page with lstDisplay=10000.

Crawl strategy: Alphabetical org name prefix search (A-Z, AA-ZZ).
Results are grouped by original_filing_number. Dedup by filing number.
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

BASE_URL = "https://business.sos.ri.gov/CorpWeb/UCCSearch"
SEARCH_PAGE = "https://business.sos.ri.gov/corpweb/uccsearch/uccsearch.aspx"
RESULTS_URL = f"{BASE_URL}/UCCSearchResults.aspx"
DOMAIN = "https://business.sos.ri.gov"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}

MAX_RETRIES = 3
ALPHABET = list(string.ascii_uppercase)
MAX_RESULTS_THRESHOLD = 500
# RI portal requires at least 2-character prefixes — single letters return no results
DIGITS = list(string.digits)
TWO_CHAR_PREFIXES = (
    [a + b for a in string.ascii_uppercase for b in string.ascii_uppercase]  # AA-ZZ
    + [d1 + d2 for d1 in DIGITS for d2 in DIGITS]  # 00-99
)

FILING_TYPE_MAP = {
    "ucc-1": "initial",
    "ucc-3 amendment": "amendment",
    "ucc-3 continuation": "continuation",
    "ucc-3 termination": "termination",
    "ucc-3 assignment": "assignment",
    "ucc-3 partial release": "partial_release",
    "ucc-3 full release": "release",
    "ucc-3 correction": "correction",
    "ucc-5": "correction",
}


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the RI scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_ri(s: str | None) -> date | None:
    """Parse RI date format: MM/DD/YYYY."""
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


def parse_search_results(html: str) -> list[dict]:
    """Parse RI search results HTML into a list of filing row dicts.

    Each dict: name, name_type, city, state, filing_type, filing_number,
    original_filing_number, filing_date, ucc1_id.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    grid = soup.find("table", id="MainContent_grdSearchResults")
    if not grid:
        return []

    results: list[dict] = []

    for row in grid.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 8:
            continue

        name = cells[0].get_text(strip=True)
        name_type = cells[1].get_text(strip=True)
        city = cells[2].get_text(strip=True)
        state = cells[3].get_text(strip=True)
        filing_type_raw = cells[4].get_text(strip=True)
        filing_number = cells[5].get_text(strip=True)
        original_filing_number = cells[6].get_text(strip=True)
        filing_date = cells[7].get_text(strip=True)

        if not filing_number or not name:
            continue

        # Extract UCC1 ID from detail link
        ucc1_id = None
        link = cells[5].find("a")
        if link and link.get("href"):
            m = re.search(r'UCC1=(\d+)', link["href"])
            if m:
                ucc1_id = m.group(1)

        results.append({
            "name": name,
            "name_type": name_type,
            "city": city or None,
            "state": state or None,
            "filing_type_raw": filing_type_raw,
            "filing_number": filing_number,
            "original_filing_number": original_filing_number,
            "filing_date": filing_date,
            "ucc1_id": ucc1_id,
        })

    return results


def _build_scraped_filings(results: list[dict]) -> list[ScrapedFiling]:
    """Group search result rows by original_filing_number into ScrapedFiling objects.

    Each unique filing_number becomes its own ScrapedFiling. Rows with the
    same original_filing_number share debtor info and are linked via
    original_filing_number field.
    """
    filings: dict[str, ScrapedFiling] = {}

    for r in results:
        fn = r["filing_number"]
        if fn in filings:
            continue

        filing_type_raw = r["filing_type_raw"]
        filing_type = FILING_TYPE_MAP.get(filing_type_raw.lower(), filing_type_raw.lower())
        filing_date = _parse_date_ri(r["filing_date"])

        # Build party from search result
        name = r["name"]
        name_type_raw = r["name_type"].upper()
        is_debtor = "DEBTOR" in name_type_raw
        is_secured = "SECURED" in name_type_raw

        party = ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=ScrapedAddress(
                city=r.get("city"),
                state=r.get("state"),
            ),
        )

        orig = r["original_filing_number"]
        is_original = fn == orig

        filing = ScrapedFiling(
            jurisdiction="RI",
            filing_number=fn,
            filing_type=filing_type,
            filing_type_detail=filing_type_raw,
            filing_category="ucc",
            filing_date=filing_date,
            status="active",
            original_filing_number=orig if not is_original else None,
            source_url=f"{RESULTS_URL}?rdoSearch=F&txtFilingNumber={fn}&SearchLapsed=False",
            raw_data=r,
        )

        if is_debtor:
            filing.debtors.append(party)
        elif is_secured:
            filing.secured_parties.append(party)

        filings[fn] = filing

    return list(filings.values())


@register_scraper
class RhodeIslandScraper(BaseScraper):
    """Rhode Island UCC scraper — GET-based search, no CAPTCHA."""

    jurisdiction = "RI"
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

    async def _init_session(self) -> bool:
        """Load search page to establish ASP.NET session cookie."""
        client = await self._get_client()
        await rate_limiter.acquire(DOMAIN)
        resp = await client.get(SEARCH_PAGE)
        if resp.status_code != 200:
            logger.error("[RI] Failed to init session: HTTP %d", resp.status_code)
            return False
        logger.info("[RI] Session initialized")
        return True

    async def _search_org(self, prefix: str) -> list[dict]:
        """Search by organization name prefix. Returns all results in one page."""
        client = await self._get_client()

        params = {
            "SearchLapsed": "False",
            "rdoSearch": "O",
            "txtLast": "",
            "txtFirst": "",
            "txtMiddle": "",
            "txtSuffix": "",
            "txtICity": "",
            "txtIState": "",
            "txtName": prefix,
            "txtOCity": "",
            "txtOState": "",
            "txtFilingNumber": "",
            "txtStartDate": "",
            "UCCSearchMethod": "B",
            "chkDebtor": "D",
            "chkSecuredParty": "",
            "chkAssignee": "",
            "lstDisplay": "10000",
        }

        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                resp = await client.get(RESULTS_URL, params=params)
                resp.raise_for_status()
                return parse_search_results(resp.text)
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning("[RI] HTTP %d, waiting %ds", e.response.status_code, wait)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[RI] HTTP %d for prefix '%s'", e.response.status_code, prefix)
                return []
            except httpx.RequestError as e:
                logger.error("[RI] Request error for prefix '%s': %s", prefix, e)
                return []

        return []

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl RI UCC filings via alphabetical org name prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            if not await self._init_session():
                return

            queue: list[str] = list(TWO_CHAR_PREFIXES)

            while queue:
                prefix = queue.pop(0)
                logger.info("[RI] Searching prefix '%s'...", prefix)

                results = await self._search_org(prefix)
                logger.info("[RI] Prefix '%s': %d rows", prefix, len(results))

                if len(results) >= MAX_RESULTS_THRESHOLD and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET + DIGITS]
                    queue = subdivided + queue
                    logger.info("[RI] Prefix '%s' hit threshold, subdividing", prefix)
                    continue

                filings = _build_scraped_filings(results)
                for filing in filings:
                    if filing.filing_number in seen:
                        continue
                    seen.add(filing.filing_number)
                    total += 1
                    yield filing

            logger.info("[RI] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the RI UCC portal is accessible."""
        try:
            client = await self._get_client()
            resp = await client.get(SEARCH_PAGE)
            await self.close()
            return resp.status_code == 200 and "UCC" in resp.text
        except Exception:
            logger.exception("[RI] Health check failed")
            return False
