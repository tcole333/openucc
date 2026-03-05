"""Illinois UCC scraper — browser-based with camoufox anti-detection.

Data source: apps.ilsos.gov/uccsearch/ (reCAPTCHA v3 protected)

Uses camoufox (Firefox anti-detection) instead of vanilla Playwright to
maintain a high reCAPTCHA v3 score. Single browser session for entire crawl
as reCAPTCHA score improves with sustained human-like browsing.

Crawl strategy: Organization debtor search with alphabetical prefix
enumeration (A-Z, AA-AZ, AAA-AZZ when cap hit). Deduplication by filing number.

Install with: uv pip install openucc[browser]
"""

import logging
import random
import string
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.base import BaseScraper
from openucc.scrapers.registry import register_scraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

PORTAL_URL = "https://apps.ilsos.gov/uccsearch/"
DOMAIN = "https://apps.ilsos.gov"

MAX_RESULTS_PER_QUERY = 50
ALPHABET = list(string.ascii_uppercase)

FILING_TYPE_MAP = {
    "initial financing statement": "initial",
    "financing statement": "initial",
    "amendment": "amendment",
    "continuation": "continuation",
    "termination": "termination",
    "assignment": "assignment",
    "correction statement": "correction",
}


def _get_bs4():
    """Import beautifulsoup4 with helpful error message."""
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the IL scraper. "
            "Install it with: uv pip install openucc[browser]"
        ) from e


def _parse_date_il(s: str | None) -> date | None:
    """Parse IL date format: MM/DD/YYYY."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None

    if "/" in s:
        parts = s.split("/")
        if len(parts) == 3:
            try:
                d = date(int(parts[2]), int(parts[0]), int(parts[1]))
                if d.year == 9999:
                    return None
                return d
            except (ValueError, IndexError):
                return None
    return None


def _parse_address_il(addr_str: str | None) -> ScrapedAddress:
    """Parse an IL address string.

    Expected formats:
        '123 MAIN ST, CHICAGO, IL 60601'
        'SUITE 400, 456 STATE ST, SPRINGFIELD, IL 62701'
    """
    if not addr_str:
        return ScrapedAddress()
    addr_str = addr_str.strip()
    if not addr_str:
        return ScrapedAddress()

    parts = [p.strip() for p in addr_str.split(",")]
    if len(parts) < 2:
        return ScrapedAddress(line1=addr_str)

    # Last part should be "ST ZIP" or "ST"
    state = None
    zip_code = None
    last = parts[-1].strip()
    tokens = last.split()
    if len(tokens) >= 2 and len(tokens[0]) == 2 and tokens[0].isalpha():
        state = tokens[0].upper()
        zip_code = tokens[1]
        parts.pop()
    elif len(tokens) == 1 and len(tokens[0]) == 2 and tokens[0].isalpha():
        state = tokens[0].upper()
        parts.pop()

    city = None
    if parts:
        city = parts.pop().strip() or None

    line1 = None
    line2 = None
    if len(parts) >= 1:
        line1 = parts[0].strip() or None
    if len(parts) >= 2:
        line2 = ", ".join(p.strip() for p in parts[1:]) or None

    return ScrapedAddress(line1=line1, line2=line2, city=city, state=state, zip=zip_code)


def parse_il_results(html: str) -> list[dict]:
    """Parse IL UCC search results HTML into filing dicts.

    Each result dict contains:
        filing_number, filing_date, lapse_date, filing_type, status,
        debtor_name, debtor_address, secured_party_name, secured_party_address

    The HTML structure is a results table with rows for each filing.
    This parser is designed for the apps.ilsos.gov/uccsearch portal.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    # Check for no results
    text = soup.get_text()
    if "no records found" in text.lower() or "no results" in text.lower():
        return []

    results: list[dict] = []

    # Look for the results table — IL portal uses a data table with class or id
    table = soup.find("table", {"class": "searchResults"})
    if not table:
        table = soup.find("table", {"id": "searchResults"})
    if not table:
        # Try any table with filing data
        tables = soup.find_all("table")
        for t in tables:
            header_text = t.get_text().lower()
            if "filing number" in header_text or "debtor" in header_text:
                table = t
                break

    if not table:
        return []

    rows = table.find_all("tr")
    for row in rows:
        cells = row.find_all("td")
        if len(cells) < 4:
            continue

        # Extract text from cells — exact column mapping will be adjusted
        # once real HTML is captured. Placeholder assumes:
        # [filing_number, filing_date, lapse_date, filing_type, debtor_name,
        #  debtor_address, secured_party_name, secured_party_address, status]
        cell_texts = [c.get_text(strip=True) for c in cells]

        filing_number = cell_texts[0] if len(cell_texts) > 0 else ""
        if not filing_number or not any(c.isdigit() for c in filing_number):
            continue

        result = {
            "filing_number": filing_number,
            "filing_date": cell_texts[1] if len(cell_texts) > 1 else "",
            "lapse_date": cell_texts[2] if len(cell_texts) > 2 else "",
            "filing_type": cell_texts[3] if len(cell_texts) > 3 else "",
            "debtor_name": cell_texts[4] if len(cell_texts) > 4 else "",
            "debtor_address": cell_texts[5] if len(cell_texts) > 5 else "",
            "secured_party_name": cell_texts[6] if len(cell_texts) > 6 else "",
            "secured_party_address": cell_texts[7] if len(cell_texts) > 7 else "",
            "status": cell_texts[8] if len(cell_texts) > 8 else "active",
        }
        results.append(result)

    return results


def _build_scraped_filings(results: list[dict]) -> list[ScrapedFiling]:
    """Convert parsed result dicts into ScrapedFiling objects."""
    filings = []
    for r in results:
        filing_type_raw = r.get("filing_type", "")
        filing_type = FILING_TYPE_MAP.get(filing_type_raw.lower().strip(), filing_type_raw.lower().strip())

        debtors = []
        debtor_name = (r.get("debtor_name") or "").strip()
        if debtor_name:
            debtors.append(
                ScrapedParty(
                    name=debtor_name,
                    name_type="organization",
                    organization_name=debtor_name,
                    address=_parse_address_il(r.get("debtor_address")),
                )
            )

        secured = []
        sp_name = (r.get("secured_party_name") or "").strip()
        if sp_name:
            secured.append(
                ScrapedParty(
                    name=sp_name,
                    name_type="organization",
                    organization_name=sp_name,
                    address=_parse_address_il(r.get("secured_party_address")),
                )
            )

        filings.append(
            ScrapedFiling(
                jurisdiction="IL",
                filing_number=r.get("filing_number", ""),
                filing_type=filing_type,
                filing_type_detail=filing_type_raw,
                filing_category="ucc",
                filing_date=_parse_date_il(r.get("filing_date")),
                lapse_date=_parse_date_il(r.get("lapse_date")),
                status=(r.get("status") or "active").lower(),
                source_url=PORTAL_URL,
                raw_data=r,
                debtors=debtors,
                secured_parties=secured,
            )
        )

    return filings


def _detect_recaptcha_block(html: str) -> bool:
    """Check if the page shows a reCAPTCHA challenge or block."""
    lower = html.lower()
    return "recaptcha-challenge" in lower or "unusual traffic" in lower or "captcha" in lower


@register_scraper
class IllinoisScraper(BaseScraper):
    """Illinois UCC scraper — camoufox browser with reCAPTCHA v3 bypass."""

    jurisdiction = "IL"
    tier = 2
    data_source_type = "browser_scrape"
    rate_limit_seconds = 3.0

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl IL UCC filings via browser-based debtor search."""
        # Lazy import to avoid failure at registration time
        from openucc.scrapers.browser import human_delay, human_type, stealth_browser

        seen_filing_numbers: set[str] = set()
        queue: list[str] = list(ALPHABET)

        async with stealth_browser() as page:
            # Navigate and warm up reCAPTCHA
            await page.goto(PORTAL_URL)
            await human_delay(2000, 4000)

            while queue:
                prefix = queue.pop(0)
                logger.info("[IL] Searching prefix '%s'...", prefix)

                html = await self._search_debtor_org(page, prefix, human_type, human_delay)
                if html is None:
                    continue

                if _detect_recaptcha_block(html):
                    cooldown = random.randint(60, 120)
                    logger.warning("[IL] reCAPTCHA block detected, cooling down %ds", cooldown)
                    import asyncio

                    await asyncio.sleep(cooldown)
                    # Retry this prefix
                    queue.insert(0, prefix)
                    continue

                results = parse_il_results(html)
                logger.info("[IL] Prefix '%s': %d results", prefix, len(results))

                # Subdivide if we hit the result cap
                if len(results) >= MAX_RESULTS_PER_QUERY and len(prefix) < 3:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info("[IL] Prefix '%s' hit cap, subdividing", prefix)
                    continue

                for filing in _build_scraped_filings(results):
                    if filing.filing_number in seen_filing_numbers:
                        continue
                    seen_filing_numbers.add(filing.filing_number)
                    yield filing

                await human_delay(2000, 4000)

        logger.info("[IL] Crawl complete: %d unique filings", len(seen_filing_numbers))

    async def _search_debtor_org(self, page, prefix: str, human_type, human_delay) -> str | None:
        """Perform an organization debtor search on the IL portal.

        Returns raw HTML of the results page, or None on error.
        """
        try:
            # Navigate to search page if not already there
            current_url = page.url
            if "uccsearch" not in current_url:
                await page.goto(PORTAL_URL)
                await human_delay(1000, 2000)

            # Select Organization radio button
            org_selector = (
                "input[value='Organization'], input[value='ORG'], "
                "input[name='searchType'][value='O']"
            )
            org_radio = page.locator(org_selector)
            if await org_radio.count() > 0:
                await org_radio.first.click()
                await human_delay(300, 600)

            # Type the search prefix
            search_input = page.locator(
                "input[name='debtorName'], input[name='orgName'], input[id='debtorName'], input[type='text']"
            )
            if await search_input.count() > 0:
                await human_type(page, search_input.first, prefix)
            else:
                logger.warning("[IL] Could not find search input field")
                return None

            # Click submit
            submit_btn = page.locator("input[type='submit'], button[type='submit']")
            if await submit_btn.count() > 0:
                await submit_btn.first.click()
            else:
                logger.warning("[IL] Could not find submit button")
                return None

            # Wait for results
            await page.wait_for_load_state("networkidle")
            await human_delay(500, 1000)

            return await page.content()

        except Exception:
            logger.exception("[IL] Error searching prefix '%s'", prefix)
            return None

    async def health_check(self) -> bool:
        """Check if the IL UCC portal is accessible via HTTP."""
        try:
            import httpx

            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(PORTAL_URL)
                return resp.status_code == 200
        except Exception:
            logger.exception("[IL] Health check failed")
            return False
