"""Kentucky UCC scraper — ASP.NET portal with wildcard org name search.

Data source: web.sos.ky.gov/ftucc/search.aspx (free, no CAPTCHA)
  Uses cookieless ASP.NET sessions (session ID embedded in URL path).
  Wildcard `%` in org name triggers non-standard search returning all matches.

Search results include debtor name, filing number, dates, and secured party.
Detail pages (GET ?filing={id}) provide addresses, collateral, and history.

Crawl strategy: Alphabetical prefix search (A%-Z%) on organization name.
All results returned in a single page (no pagination). If a prefix returns
too many results, subdivide (AA%-AZ%). Dedup by filing number.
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
    ScrapedCollateral,
    ScrapedFiling,
    ScrapedHistoryEntry,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://web.sos.ky.gov/ftucc"
DOMAIN = "https://web.sos.ky.gov"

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

FILING_TYPE_MAP = {
    "initial financing statement": "initial",
    "financing statement amendment": "amendment",
    "amendment": "amendment",
    "continuation": "continuation",
    "termination": "termination",
    "assignment": "assignment",
    "correction statement": "correction",
}

STATUS_MAP = {
    "a": "active",
    "l": "lapsed",
    "t": "terminated",
}


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the KY scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_ky(s: str | None) -> date | None:
    """Parse KY date: 'M/D/YYYY H:MM AM' or 'M/D/YYYY H:MM:SS AM'."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None

    for fmt in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.year == 9999:
                return None
            return dt.date()
        except ValueError:
            continue
    return None


def _parse_address_ky(addr_parts: list[str]) -> ScrapedAddress:
    """Parse KY address from <br>-separated lines.

    Typical format: ['259 THREE MILE ROAD', 'BEATTYVILLE KY 41311']
    or: ['P.O. Box 29071', 'Glendale CA 91209-9071']
    """
    if not addr_parts:
        return ScrapedAddress()

    parts = [p.strip() for p in addr_parts if p.strip()]
    if not parts:
        return ScrapedAddress()

    if len(parts) == 1:
        return ScrapedAddress(line1=parts[0])

    # Last line is typically "CITY ST ZIP"
    last = parts[-1]
    address = ScrapedAddress(line1=parts[0])
    if len(parts) > 2:
        address.line2 = parts[1]

    # Parse "CITY ST ZIP" from last line
    # Try matching "CITY STATE ZIP" pattern
    m = re.match(r'^(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$', last, re.I)
    if m:
        address.city = m.group(1).strip()
        address.state = m.group(2).upper()
        address.zip = m.group(3)
    else:
        # Try just "CITY STATE"
        m = re.match(r'^(.+?)\s+([A-Z]{2})$', last, re.I)
        if m:
            address.city = m.group(1).strip()
            address.state = m.group(2).upper()
        else:
            # Can't parse — put it all in city
            address.city = last

    return address


def parse_search_results(html: str) -> list[dict]:
    """Parse KY search results HTML into a list of filing dicts.

    Each dict contains: debtor_name, filing_number, filing_id, file_date,
    lapse_date, secured_party_name.

    Handles both standard and non-standard result tables.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    results: list[dict] = []

    # Try both standard and non-standard tables
    for table_id in (
        "ctl00_ContentPlaceHolder1_searchlist1_Table1",
        "ctl00_ContentPlaceHolder1_searchlist2_Table1",
    ):
        table = soup.find("table", id=table_id)
        if not table:
            continue

        for row in table.find_all("tr"):
            if "Headerbg" in (row.get("class") or []):
                continue

            cells = row.find_all("td")
            if len(cells) < 4:
                continue

            debtor_name = cells[0].get_text(strip=True)
            filing_number = cells[1].get_text(strip=True)
            file_date = cells[2].get_text(strip=True)
            lapse_date = cells[3].get_text(strip=True)
            secured_party = cells[4].get_text(strip=True) if len(cells) > 4 else None

            # Extract filing_id from link
            link = cells[0].find("a")
            filing_id = None
            if link and link.get("href"):
                m = re.search(r'filing=(\d+)', link["href"])
                if m:
                    filing_id = m.group(1)

            if not filing_number or not filing_id:
                continue

            results.append({
                "debtor_name": debtor_name,
                "filing_number": filing_number,
                "filing_id": filing_id,
                "file_date": file_date,
                "lapse_date": lapse_date,
                "secured_party_name": secured_party,
            })

    return results


def parse_filing_detail(html: str) -> dict:
    """Parse KY filing detail page into structured dict.

    Returns dict with keys: filing_number, filing_date, lapse_date, status,
    debtors, secured_parties, collateral, history, images.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")
    prefix = "ctl00_ContentPlaceHolder1_showentity1_"

    result: dict = {
        "filing_number": None,
        "filing_date": None,
        "lapse_date": None,
        "status": None,
        "debtors": [],
        "secured_parties": [],
        "collateral": [],
        "history": [],
    }

    # Parse summary panel
    summary = soup.find(id=f"{prefix}SummaryPanel")
    if summary:
        for row in summary.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            label = cells[0].get_text(strip=True).lower()
            value = cells[1].get_text(strip=True)
            if "file number" in label:
                result["filing_number"] = value
            elif "filing date" in label:
                result["filing_date"] = value
            elif "lapse date" in label:
                result["lapse_date"] = value
            elif "status" in label:
                result["status"] = value

    # Parse names panel (debtors, secured parties)
    names = soup.find(id=f"{prefix}NamesPanel")
    if names:
        for row in names.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 3:
                continue

            # First cell has "Role<br>Name" pattern
            name_cell = cells[0]
            text_parts = []
            for child in name_cell.children:
                if hasattr(child, "name") and child.name == "br":
                    text_parts.append("\n")
                elif hasattr(child, "get_text"):
                    text_parts.append(child.get_text())
                else:
                    text_parts.append(str(child))

            full_text = "".join(text_parts).strip()
            lines = [ln.strip() for ln in full_text.split("\n") if ln.strip()]
            if len(lines) < 2:
                continue

            role = lines[0].lower()
            name = lines[1]

            # Address: <br>-separated in third cell
            addr_cell = cells[2]
            addr_parts = []
            for child in addr_cell.children:
                if hasattr(child, "name") and child.name == "br":
                    addr_parts.append("\n")
                elif hasattr(child, "get_text"):
                    addr_parts.append(child.get_text())
                else:
                    addr_parts.append(str(child))
            addr_lines = [ln.strip() for ln in "".join(addr_parts).split("\n") if ln.strip()]

            party_info = {"name": name, "address_parts": addr_lines}

            if "debtor" in role:
                result["debtors"].append(party_info)
            elif "secured" in role:
                result["secured_parties"].append(party_info)
            # Skip "Filer" entries — not needed for UCC data

    # Parse collateral panel
    collateral = soup.find(id=f"{prefix}CollateralPanel")
    if collateral:
        for row in collateral.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            desc = cells[1].get_text(strip=True)
            if desc and "collateral description" not in desc.lower():
                result["collateral"].append(desc)

    # Parse actions panel (history)
    actions = soup.find(id=f"{prefix}ActionsPanel")
    if actions:
        for row in actions.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 3:
                continue
            action = cells[0].get_text(strip=True)
            action_date = cells[1].get_text(strip=True)
            if action and "action" not in action.lower():
                result["history"].append({
                    "action": action,
                    "date": action_date,
                })

    return result


def _build_scraped_filing(detail: dict, search_info: dict | None = None) -> ScrapedFiling:
    """Convert parsed detail dict into a ScrapedFiling."""
    filing_number = detail.get("filing_number") or ""
    filing_date = _parse_date_ky(detail.get("filing_date"))
    lapse_date = _parse_date_ky(detail.get("lapse_date"))

    # Parse status
    raw_status = (detail.get("status") or "").strip()
    status_letter = raw_status[0].lower() if raw_status else "a"
    status = STATUS_MAP.get(status_letter, "active")

    # Build debtors
    debtors = []
    for d in detail.get("debtors", []):
        name = d["name"]
        addr = _parse_address_ky(d.get("address_parts", []))
        debtors.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=addr,
        ))

    # Build secured parties
    secured = []
    for sp in detail.get("secured_parties", []):
        name = sp["name"]
        addr = _parse_address_ky(sp.get("address_parts", []))
        secured.append(ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=addr,
        ))

    # Build collateral
    collateral = []
    for desc in detail.get("collateral", []):
        collateral.append(ScrapedCollateral(description=desc))

    # Build history
    history = []
    for h in detail.get("history", []):
        action = h.get("action", "")
        action_type = FILING_TYPE_MAP.get(action.lower(), action.lower())
        history.append(ScrapedHistoryEntry(
            action_type=action_type,
            action_date=_parse_date_ky(h.get("date")),
            description=action,
        ))

    # Determine filing type from history (first entry is most recent action)
    filing_type = None
    filing_type_detail = None
    if history:
        # Last entry in history is the initial filing type
        initial = history[-1]
        filing_type = initial.action_type
        filing_type_detail = initial.description

    filing_id = search_info.get("filing_id") if search_info else None

    return ScrapedFiling(
        jurisdiction="KY",
        filing_number=filing_number,
        filing_type=filing_type,
        filing_type_detail=filing_type_detail,
        filing_category="ucc",
        filing_date=filing_date,
        lapse_date=lapse_date,
        status=status,
        source_url=f"{BASE_URL}/search.aspx?filing={filing_id}" if filing_id else None,
        raw_data=detail,
        debtors=debtors,
        secured_parties=secured,
        collateral=collateral,
        history=history,
    )


@register_scraper
class KentuckyScraper(BaseScraper):
    """Kentucky UCC scraper — ASP.NET portal with wildcard name search."""

    jurisdiction = "KY"
    tier = 2
    data_source_type = "web_scrape"
    rate_limit_seconds = 2.0

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._session_url: str | None = None
        self._viewstate: str = ""
        self._viewstate_generator: str = ""
        self._event_validation: str = ""
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers=HEADERS,
                timeout=30.0,
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def _extract_aspnet_fields(self, html: str) -> None:
        """Extract __VIEWSTATE, __VIEWSTATEGENERATOR, __EVENTVALIDATION."""
        m = re.search(r'name="__VIEWSTATE" id="__VIEWSTATE" value="([^"]+)"', html)
        if m:
            self._viewstate = m.group(1)
        m = re.search(r'name="__VIEWSTATEGENERATOR" id="__VIEWSTATEGENERATOR" value="([^"]+)"', html)
        if m:
            self._viewstate_generator = m.group(1)
        m = re.search(r'name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="([^"]+)"', html)
        if m:
            self._event_validation = m.group(1)

    async def _init_session(self) -> bool:
        """Initialize ASP.NET cookieless session."""
        client = await self._get_client()
        await rate_limiter.acquire(DOMAIN)
        resp = await client.get(f"{BASE_URL}/search.aspx")
        if resp.status_code != 200:
            logger.error("[KY] Failed to init session: HTTP %d", resp.status_code)
            return False

        self._session_url = str(resp.url)
        self._extract_aspnet_fields(resp.text)
        logger.info("[KY] Session initialized: %s", self._session_url)
        return True

    async def _request(self, url: str, *, method: str = "GET", data: dict | None = None) -> str | None:
        """Make HTTP request with rate limiting and retry."""
        client = await self._get_client()

        for retry in range(MAX_RETRIES + 1):
            await rate_limiter.acquire(DOMAIN)
            try:
                if method == "POST" and data is not None:
                    resp = await client.post(url, data=data)
                else:
                    resp = await client.get(url)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                status = e.response.status_code
                if status in (429, 503) and retry < MAX_RETRIES:
                    wait = (2**retry) * 5
                    logger.warning("[KY] HTTP %d, waiting %ds (retry %d)", status, wait, retry + 1)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[KY] HTTP %d for %s", status, url)
                return None
            except httpx.RequestError as e:
                logger.error("[KY] Request error: %s", e)
                return None

        return None

    async def _search_org(self, prefix: str) -> list[dict]:
        """Search by organization name with wildcard."""
        if not self._session_url:
            return []

        form_data = {
            "__VIEWSTATE": self._viewstate,
            "__VIEWSTATEGENERATOR": self._viewstate_generator,
            "__EVENTVALIDATION": self._event_validation,
            "ctl00$ContentPlaceHolder1$SearchForm1$tOrgname": f"{prefix}%",
            "ctl00$ContentPlaceHolder1$SearchForm1$tYear": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tSeq": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tCkd": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tIlname": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tIfname": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tImname": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$tSuffix": "",
            "ctl00$ContentPlaceHolder1$SearchForm1$bSearch": "Search",
        }

        html = await self._request(self._session_url, method="POST", data=form_data)
        if not html:
            return []

        # Update ASP.NET fields from response for next request
        self._extract_aspnet_fields(html)

        return parse_search_results(html)

    async def _get_detail(self, filing_id: str) -> dict | None:
        """Fetch filing detail page."""
        if not self._session_url:
            return None

        base = self._session_url.split("?")[0]
        url = f"{base}?filing={filing_id}"
        html = await self._request(url)
        if not html:
            return None

        # Update ASP.NET fields
        self._extract_aspnet_fields(html)

        return parse_filing_detail(html)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl KY UCC filings via alphabetical org name prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            if not await self._init_session():
                return

            queue: list[str] = list(ALPHABET)

            while queue:
                prefix = queue.pop(0)
                logger.info("[KY] Searching prefix '%s%%'...", prefix)

                results = await self._search_org(prefix)
                logger.info("[KY] Prefix '%s%%': %d results", prefix, len(results))

                # Subdivide if too many results
                if len(results) >= MAX_RESULTS_THRESHOLD and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info("[KY] Prefix '%s%%' hit threshold, subdividing", prefix)
                    continue

                # Fetch detail for each unique filing
                for r in results:
                    fn = r["filing_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    detail = await self._get_detail(r["filing_id"])
                    if not detail:
                        continue

                    filing = _build_scraped_filing(detail, search_info=r)
                    total += 1
                    yield filing

            logger.info("[KY] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the KY UCC portal is accessible."""
        try:
            client = await self._get_client()
            resp = await client.get(f"{BASE_URL}/search.aspx")
            await self.close()
            return resp.status_code == 200 and "UCC" in resp.text
        except Exception:
            logger.exception("[KY] Health check failed")
            return False
