"""New Jersey UCC scraper — ASP.NET non-certified search on njportal.com.

Data source: njportal.com/ucc/search/noncertifiedsearch.aspx (free, public)
  3-step ASP.NET WebForms wizard: select search type → enter name → results.
  No CAPTCHA, no auth. Requires TLS fingerprinting (rejects httpx).

Organization search results: org_name, city, filing_number, status, date.
Individual search results: last, first, middle, city, filing_number, status, date.

No secured party, collateral, or lapse date in free search results.

Crawl strategy: Alphabetical prefix search (A-Z) on organization name.
10 results per page, paginated via ASP.NET __doPostBack. Dedup by filing number.
"""

import logging
import re
import string
from collections.abc import AsyncIterator
from datetime import date, datetime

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

SEARCH_URL = "https://www.njportal.com/ucc/search/noncertifiedsearch.aspx"
DOMAIN = "https://www.njportal.com"
PORTAL_URL = "https://www.njportal.com/ucc/search/noncertifiedsearch.aspx"

ORG_GRID_ID = "ctl00_mainContent_DebtorSearch1_Wizard1_orgResults_orgResultsGridView"
IND_GRID_ID = "ctl00_mainContent_DebtorSearch1_Wizard1_indResults_indResultsGridView"
NO_RESULTS_ID = "ctl00_mainContent_DebtorSearch1_Wizard1_pnlReportNoResults"

PAGE_SIZE = 10
ALPHABET = list(string.ascii_uppercase)

MAX_RETRIES = 3


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the NJ scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_nj(s: str | None) -> date | None:
    """Parse NJ date: 'MM/DD/YYYY' or 'M/D/YYYY 12:00:00 AM'."""
    if not s or not s.strip():
        return None
    s = s.strip().split(" ")[0]
    try:
        dt = datetime.strptime(s, "%m/%d/%Y")
        if dt.year >= 9999:
            return None
        return dt.date()
    except ValueError:
        return None


def _extract_aspnet_fields(html: str) -> dict[str, str]:
    """Extract __VIEWSTATE, __VIEWSTATEGENERATOR, __EVENTVALIDATION from HTML."""
    fields = {}
    for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
        m = re.search(rf'name="{name}"[^>]*value="([^"]*)"', html)
        if m:
            fields[name] = m.group(1)
    return fields


def parse_org_results(html: str) -> list[dict]:
    """Parse organization search results grid.

    Returns list of dicts: org_name, city, filing_number, filing_status,
    filing_date, page_count.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    table = soup.find("table", id=ORG_GRID_ID)
    if not table:
        return []

    results = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 7:
            continue
        # Skip pager rows (contain nested tables)
        if cells[0].find("table"):
            continue

        # Col 0: checkbox, 1: org name, 2: city, 3: filing number,
        # 4: filing status, 5: filing date, 6: filing date full, 7: page count
        org_name = cells[1].get_text(strip=True)
        if not org_name:
            continue

        result = {
            "org_name": org_name,
            "city": cells[2].get_text(strip=True),
            "filing_number": cells[3].get_text(strip=True),
            "filing_status": cells[4].get_text(strip=True),
            "filing_date": cells[5].get_text(strip=True),
        }
        if len(cells) > 7:
            result["page_count"] = cells[7].get_text(strip=True)

        if result["filing_number"]:
            results.append(result)

    return results


def parse_ind_results(html: str) -> list[dict]:
    """Parse individual search results grid.

    Returns list of dicts: last_name, first_name, middle_name, city,
    filing_number, filing_status, filing_date, page_count.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    table = soup.find("table", id=IND_GRID_ID)
    if not table:
        return []

    results = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 8:
            continue
        if cells[0].find("table"):
            continue

        last_name = cells[1].get_text(strip=True)
        if not last_name:
            continue

        result = {
            "last_name": last_name,
            "first_name": cells[2].get_text(strip=True),
            "middle_name": cells[3].get_text(strip=True),
            "city": cells[4].get_text(strip=True),
            "filing_number": cells[5].get_text(strip=True),
            "filing_status": cells[6].get_text(strip=True),
            "filing_date": cells[7].get_text(strip=True),
        }
        if len(cells) > 8:
            result["page_count"] = cells[8].get_text(strip=True)

        if result["filing_number"]:
            results.append(result)

    return results


def _parse_total_count(html: str) -> int:
    """Extract total debtor count from pagination span."""
    m = re.search(r'Total Debtors (\d+)', html)
    return int(m.group(1)) if m else 0


def _build_scraped_filing(result: dict) -> ScrapedFiling:
    """Build a ScrapedFiling from an org or individual search result."""
    filing_number = result["filing_number"]
    filing_date = _parse_date_nj(result.get("filing_date"))

    status_raw = (result.get("filing_status") or "Active").lower()
    if status_raw == "lapsed":
        status = "lapsed"
    elif status_raw == "terminated":
        status = "terminated"
    else:
        status = "active"

    # Build debtor
    city = result.get("city")
    address = ScrapedAddress(city=city, state="NJ" if city else None)

    if "org_name" in result:
        name = result["org_name"]
        debtor = ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=address,
        )
    else:
        first = result.get("first_name", "")
        middle = result.get("middle_name", "")
        last = result.get("last_name", "")
        parts = [p for p in [first, middle, last] if p]
        name = " ".join(parts)
        debtor = ScrapedParty(
            name=name,
            name_type="individual",
            first_name=first or None,
            middle_name=middle or None,
            last_name=last or None,
            address=address,
        )

    return ScrapedFiling(
        jurisdiction="NJ",
        filing_number=filing_number,
        filing_type=None,
        filing_category="ucc",
        filing_date=filing_date,
        status=status,
        debtors=[debtor],
        source_url=PORTAL_URL,
        raw_data=result,
    )


@register_scraper
class NewJerseyScraper(BaseScraper):
    """New Jersey UCC scraper — ASP.NET non-certified search."""

    jurisdiction = "NJ"
    tier = 3  # Limited data (no secured party, no collateral)
    data_source_type = "web_scrape"
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = "Organization search workflow only; individual debtor enumeration is not implemented."
    enumeration_strategy = "prefix"
    rate_limit_seconds = 2.0

    def __init__(self) -> None:
        self._aspnet_fields: dict[str, str] = {}
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _init_session(self, session) -> bool:
        """Load the search page and extract ASP.NET fields."""
        resp = await tls_request(session, "GET", SEARCH_URL, domain=DOMAIN)
        if resp.status_code != 200:
            logger.error("[NJ] Failed to load search page: HTTP %d", resp.status_code)
            return False

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        if "__VIEWSTATE" not in self._aspnet_fields:
            logger.error("[NJ] Failed to extract __VIEWSTATE")
            return False

        logger.info("[NJ] Session initialized")
        return True

    async def _select_org_search(self, session) -> bool:
        """Step 1: Select Organization search type."""
        form_data = {
            **self._aspnet_fields,
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "ctl00$mainContent$DebtorSearch1$Wizard1$radioSwitchOrgPerson": "Organization",
            "ctl00$mainContent$DebtorSearch1$Wizard1$radioOutputList": "StatusReport",
            "ctl00$mainContent$DebtorSearch1$Wizard1$StartNavigationTemplateContainerID$btnContinue": "Continue",
        }

        resp = await tls_request(
            session, "POST", SEARCH_URL, domain=DOMAIN, data=form_data,
        )
        if resp.status_code != 200:
            logger.error("[NJ] Failed step 1: HTTP %d", resp.status_code)
            return False

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        return True

    async def _search_org(self, session, org_name: str, include_lapsed: bool = True) -> str | None:
        """Step 2: Submit organization search and return results HTML."""
        form_data = {
            **self._aspnet_fields,
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "ctl00$mainContent$DebtorSearch1$Wizard1$txtOrganizationName": org_name,
            "ctl00$mainContent$DebtorSearch1$Wizard1$txtOrgCity": "",
            "ctl00$mainContent$DebtorSearch1$Wizard1$StepNavigationTemplateContainerID$btnContinue": "Search",
        }
        if include_lapsed:
            form_data["ctl00$mainContent$DebtorSearch1$Wizard1$cbIncludeLapsedOrg"] = "on"

        resp = await tls_request(
            session, "POST", SEARCH_URL, domain=DOMAIN, data=form_data,
        )
        if resp.status_code != 200:
            logger.error("[NJ] Search failed: HTTP %d", resp.status_code)
            return None

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        return resp.text

    async def _get_page(self, session, page_num: int, grid_id: str) -> str | None:
        """Navigate to a specific page of results via __doPostBack."""
        form_data = {
            **self._aspnet_fields,
            "__EVENTTARGET": grid_id.replace("_", "$"),
            "__EVENTARGUMENT": f"Page${page_num}",
        }

        resp = await tls_request(
            session, "POST", SEARCH_URL, domain=DOMAIN, data=form_data,
        )
        if resp.status_code != 200:
            return None

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        return resp.text

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl NJ UCC filings via alphabetical org name prefix search."""
        seen: set[str] = set()
        total = 0

        async with tls_session() as session:
            if not await self._init_session(session):
                return

            for prefix in ALPHABET:
                logger.info("[NJ] Searching prefix '%s'...", prefix)

                # Must re-select org search for each prefix (ASP.NET wizard resets)
                if not await self._select_org_search(session):
                    continue

                html = await self._search_org(session, prefix)
                if not html:
                    continue

                # Check for no results
                if NO_RESULTS_ID.replace("_", "_") in html and "did not return any results" in html:
                    logger.info("[NJ] Prefix '%s': no results", prefix)
                    continue

                total_count = _parse_total_count(html)
                logger.info("[NJ] Prefix '%s': %d total debtors", prefix, total_count)

                # Parse first page
                results = parse_org_results(html)
                for r in results:
                    fn = r["filing_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)
                    total += 1
                    yield _build_scraped_filing(r)

                # Fetch remaining pages
                if total_count > PAGE_SIZE:
                    pages_needed = (total_count + PAGE_SIZE - 1) // PAGE_SIZE
                    for page in range(2, pages_needed + 1):
                        page_html = await self._get_page(session, page, ORG_GRID_ID)
                        if not page_html:
                            break
                        page_results = parse_org_results(page_html)
                        if not page_results:
                            break
                        for r in page_results:
                            fn = r["filing_number"]
                            if fn in seen:
                                continue
                            seen.add(fn)
                            total += 1
                            yield _build_scraped_filing(r)

            logger.info("[NJ] Crawl complete: %d unique filings", total)

    async def health_check(self) -> bool:
        """Check if the NJ portal is accessible."""
        try:
            async with tls_session(timeout=15) as session:
                resp = await tls_request(
                    session, "GET", SEARCH_URL,
                    domain=DOMAIN,
                    rate_limit=False,
                )
                return resp.status_code == 200 and "Uniform Commercial Code" in resp.text
        except Exception:
            logger.exception("[NJ] Health check failed")
            return False
