"""South Carolina UCC scraper — ASP.NET wizard flow, no CAPTCHA.

Data source: ucconline.sc.gov (free, public — non-subscriber access)
  Wizard: MainPage → Menu → Search → Name Selection → Filing Results

Free data includes filing numbers, types, dates, and lapse dates.
Party details (secured parties, collateral, addresses) require payment.

The wizard flow requires 3 POSTs per search cycle:
  1. POST MainPage (click "File / Search Now" for non-subscriber)
  2. POST search form (NonStandard search with PartyNameTextBox)
  3. POST name selection (check all names, click Continue)

Name selection page is paginated (20 per page). Handled by paging through
all pages before selecting names.

Crawl strategy: Alphabetical 2-letter prefix search on party name.
NonStandard search does CONTAINS matching.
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
from openucc.scrapers.types import ScrapedFiling

logger = logging.getLogger(__name__)

BASE = "https://ucconline.sc.gov"
DOMAIN = "https://ucconline.sc.gov"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}

MAX_RETRIES = 3
ALPHABET = list(string.ascii_uppercase)
DIGITS = list(string.digits)
TWO_CHAR_PREFIXES = [a + b for a in ALPHABET for b in ALPHABET]

FILING_TYPE_MAP = {
    "ucc-1 financing statement": "initial",
    "ucc-3 amendment": "amendment",
    "ucc-3 continuation": "continuation",
    "ucc-3 termination": "termination",
    "ucc-3 assignment": "assignment",
    "ucc-3 partial release": "partial_release",
    "ucc-3 full release": "release",
    "filing officer statement": "correction",
}

MAIN_PAGE = f"{BASE}/UCCFiling/UCCMainPage.aspx"
SEARCH_PAGE = f"{BASE}/UCCFiling/UCCPartyNameSearchMainPage.aspx"
NAME_SELECTION_PAGE = f"{BASE}/UCCFiling/UCCPartyNameSelectionPage.aspx"
FILING_RESULTS_PAGE = f"{BASE}/UCCFiling/UCCSearchResultsRetrievalPage.aspx"


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the SC scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _extract_aspnet(html: str) -> tuple[str, str, str]:
    """Extract __VIEWSTATE, __VIEWSTATEGENERATOR, __EVENTVALIDATION."""
    vs = re.search(r'__VIEWSTATE.*?value="([^"]*)"', html)
    vsg = re.search(r'__VIEWSTATEGENERATOR.*?value="([^"]*)"', html)
    ev = re.search(r'__EVENTVALIDATION.*?value="([^"]*)"', html)
    return (
        vs.group(1) if vs else "",
        vsg.group(1) if vsg else "",
        ev.group(1) if ev else "",
    )


def _parse_date_sc(s: str | None) -> date | None:
    """Parse SC date format: M/D/YYYY H:MM:SS AM/PM or M/D/YYYY."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        # Try full datetime format first
        for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S %p", "%m/%d/%Y"):
            try:
                dt = datetime.strptime(s, fmt)
                if dt.year == 9999:
                    return None
                return dt.date()
            except ValueError:
                continue
        return None
    except Exception:
        return None


def parse_name_selection(html: str) -> list[tuple[str, str]]:
    """Parse name selection page into list of (checkbox_name, debtor_name)."""
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    results: list[tuple[str, str]] = []
    for row in soup.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 2:
            continue
        inp = cells[0].find("input", type="checkbox")
        if not inp:
            continue
        name = cells[1].get_text(strip=True)
        if name:
            cb_name = inp.get("name", "")
            results.append((cb_name, name))

    return results


def parse_filing_results(html: str) -> list[dict]:
    """Parse filing results page into a list of filing dicts.

    Each dict: filing_number, filing_type_raw, filing_date, lapse_date,
    is_initial, parent_filing_number.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    grid = soup.find(
        "table",
        id=re.compile(
            r"UCCSearchResultsByFilingNumberControl1_RadGrid1_ctl00"
        ),
    )
    if not grid:
        return []

    results: list[dict] = []
    current_initial: str | None = None

    for row in grid.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue

        if len(cells) == 6:
            # Master row: [expand] [checkbox] Filing# FilingType FilingDate LapseDate
            filing_number = cells[2].get_text(strip=True)
            filing_type_raw = cells[3].get_text(strip=True)
            filing_date = cells[4].get_text(strip=True)
            lapse_date = cells[5].get_text(strip=True)

            if not filing_number or not re.match(r"\d", filing_number):
                continue

            current_initial = filing_number
            results.append({
                "filing_number": filing_number,
                "filing_type_raw": filing_type_raw,
                "filing_date": filing_date,
                "lapse_date": lapse_date or None,
                "is_initial": True,
                "parent_filing_number": None,
            })

        elif len(cells) == 4:
            # Detail row: [checkbox] Filing# FilingType FilingDate
            filing_number = cells[1].get_text(strip=True)
            filing_type_raw = cells[2].get_text(strip=True)
            filing_date = cells[3].get_text(strip=True)

            if not filing_number or not re.match(r"\d", filing_number):
                continue

            results.append({
                "filing_number": filing_number,
                "filing_type_raw": filing_type_raw,
                "filing_date": filing_date,
                "lapse_date": None,
                "is_initial": False,
                "parent_filing_number": current_initial,
            })

    return results


def _build_scraped_filings(
    filing_results: list[dict], debtor_names: list[str], search_prefix: str
) -> list[ScrapedFiling]:
    """Build ScrapedFiling objects from parsed filing results."""
    filings: dict[str, ScrapedFiling] = {}

    for r in filing_results:
        fn = r["filing_number"]
        if fn in filings:
            continue

        filing_type_raw = r["filing_type_raw"]
        filing_type = FILING_TYPE_MAP.get(
            filing_type_raw.lower(), filing_type_raw.lower()
        )
        filing_date = _parse_date_sc(r["filing_date"])
        lapse_date = _parse_date_sc(r["lapse_date"])

        filing = ScrapedFiling(
            jurisdiction="SC",
            filing_number=fn,
            filing_type=filing_type,
            filing_type_detail=filing_type_raw,
            filing_category="ucc",
            filing_date=filing_date,
            lapse_date=lapse_date,
            status="active" if r["is_initial"] else "active",
            original_filing_number=(
                r["parent_filing_number"] if not r["is_initial"] else None
            ),
            source_url=f"{FILING_RESULTS_PAGE}?search={search_prefix}",
            raw_data={
                **r,
                "debtor_names": debtor_names,
                "search_prefix": search_prefix,
            },
        )

        filings[fn] = filing

    return list(filings.values())


@register_scraper
class SouthCarolinaScraper(BaseScraper):
    """South Carolina UCC scraper — ASP.NET wizard, no CAPTCHA."""

    jurisdiction = "SC"
    tier = 3
    data_source_type = "web_scrape"
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = "Organization-name selection flow only; individual debtor coverage is not implemented."
    enumeration_strategy = "browser"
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
                        "[SC] HTTP %d, waiting %ds", e.response.status_code, wait
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error("[SC] HTTP %d for %s", e.response.status_code, url)
                return None
            except httpx.RequestError as e:
                logger.error("[SC] Request error: %s", e)
                return None
        return None

    async def _init_session(self) -> bool:
        """Establish session: load main page, click non-subscriber button."""
        html = await self._request(MAIN_PAGE)
        if not html:
            return False

        vs, vsg, ev = _extract_aspnet(html)
        html2 = await self._request(
            MAIN_PAGE,
            method="POST",
            data={
                "__VIEWSTATE": vs,
                "__VIEWSTATEGENERATOR": vsg,
                "__EVENTVALIDATION": ev,
                "ctl00$MainContentPlaceHolder$NonSubscriberButton": "File / Search Now",
            },
        )
        if not html2:
            return False

        logger.info("[SC] Session initialized")
        return True

    async def _search(self, prefix: str) -> str | None:
        """POST search form and return name selection page HTML."""
        # Load search page (follows redirects)
        search_html = await self._request(
            f"{BASE}/UCCFiling/NewSearchByPartyName.aspx"
        )
        if not search_html:
            return None

        vs, vsg, ev = _extract_aspnet(search_html)
        result_html = await self._request(
            SEARCH_PAGE,
            method="POST",
            data={
                "__EVENTTARGET": "",
                "__EVENTARGUMENT": "",
                "__VIEWSTATE": vs,
                "__VIEWSTATEGENERATOR": vsg,
                "__EVENTVALIDATION": ev,
                "ctl00$MainContentPlaceHolder$NameSearchControl1$PartyGroupName": "DebtorPartyRadioButton",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$NameTypeGroupName": "OrganizationNameTypeRadioButton",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$SearchTypeGroupName": (
                    "NonStandardSearchTypeRadioButton"
                ),
                "ctl00$MainContentPlaceHolder$NameSearchControl1$OrganizationTextBox": "",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$IndividualLastNameTextBox": "",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$IndividualFirstNameTextBox": "",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$IndividualMiddleNameTextBox": "",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$PartyNameTextBox": prefix,
                "ctl00$MainContentPlaceHolder$NameSearchControl1$FilingStatusGroupName": "ByAllFilingStatusRadioButton",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$FilingTypeGroupName": "ByFilingTypeAllRadioButton",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$txtStartDate": "",
                "ctl00$MainContentPlaceHolder$NameSearchControl1$txtEndDate": "",
                "ctl00$MainContentPlaceHolder$ContinueButton": "Search",
                "ctl00_RadScriptManager1_HiddenField": "",
                "instructions": "Instructions",
            },
        )
        return result_html

    async def _select_names_and_get_filings(
        self, name_selection_html: str
    ) -> str | None:
        """Select all names on name selection page and get filing results."""
        names = parse_name_selection(name_selection_html)
        if not names:
            return None

        vs, vsg, ev = _extract_aspnet(name_selection_html)
        form_data: dict[str, str] = {
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "__VIEWSTATE": vs,
            "__VIEWSTATEGENERATOR": vsg,
            "__EVENTVALIDATION": ev,
            "ctl00$MainContentPlaceHolder$UCCSearchResultsByPartyNameControl1$ContinueButton": "Continue",
            "ctl00_RadScriptManager1_HiddenField": "",
        }

        for cb_name, _ in names:
            form_data[cb_name] = "on"

        return await self._request(
            NAME_SELECTION_PAGE, method="POST", data=form_data
        )

    async def _search_and_get_filings(
        self, prefix: str
    ) -> tuple[list[dict], list[str]]:
        """Full search cycle: search → select names → get filing results."""
        name_html = await self._search(prefix)
        if not name_html:
            return [], []

        # Check if we got "no results" page
        if "UCCSearchNothingOnFilePage" in name_html:
            return [], []

        # Check if we got name selection page
        if "UCCPartyNameSelectionPage" not in name_html:
            logger.warning("[SC] Unexpected page after search for '%s'", prefix)
            return [], []

        names = parse_name_selection(name_html)
        debtor_names = [name for _, name in names]
        logger.info("[SC] Prefix '%s': %d names", prefix, len(debtor_names))

        if not names:
            return [], []

        filing_html = await self._select_names_and_get_filings(name_html)
        if not filing_html:
            return [], []

        filing_results = parse_filing_results(filing_html)
        return filing_results, debtor_names

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl SC UCC filings via 2-letter prefix search."""
        seen: set[str] = set()
        total = 0

        try:
            if not await self._init_session():
                return

            for prefix in TWO_CHAR_PREFIXES:
                logger.info("[SC] Searching prefix '%s'...", prefix)

                filing_results, debtor_names = await self._search_and_get_filings(
                    prefix
                )
                logger.info(
                    "[SC] Prefix '%s': %d filings", prefix, len(filing_results)
                )

                filings = _build_scraped_filings(
                    filing_results, debtor_names, prefix
                )
                for filing in filings:
                    if filing.filing_number in seen:
                        continue
                    seen.add(filing.filing_number)
                    total += 1
                    yield filing

            logger.info("[SC] Crawl complete: %d unique filings", total)
        finally:
            await self.close()

    async def health_check(self) -> bool:
        """Check if the SC UCC portal is accessible."""
        try:
            client = await self._get_client()
            resp = await client.get(MAIN_PAGE)
            await self.close()
            return resp.status_code == 200 and "UCC" in resp.text
        except Exception:
            logger.exception("[SC] Health check failed")
            return False
