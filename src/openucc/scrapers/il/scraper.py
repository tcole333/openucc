"""Illinois UCC scraper — browser-based with camoufox anti-detection.

Data source: apps.ilsos.gov/uccsearch/ (reCAPTCHA v3 protected)

Uses camoufox (Firefox anti-detection) instead of vanilla Playwright to
maintain a high reCAPTCHA v3 score. Single browser session for entire crawl
as reCAPTCHA score improves with sustained human-like browsing.

Search results table has 4 columns:
  File Number | Filing Date/Time | Name/Address (debtor) | Secured Party
Name and address are combined in the same cell, separated by <br> tags.
No lapse date, filing type, or status is available in search results.

Crawl strategy: Organization debtor search ("Search by Debtor Business Name",
RA-9 mode) with alphabetical prefix enumeration (A-Z, AA-AZ, AAA-AZZ when
cap hit). Deduplication by filing number.

Install with: uv pip install openucc[browser]
"""

import logging
import random
import re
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
    """Parse IL date format: MM/DD/YYYY (optionally with time on next line)."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None

    # Take only the date part (first line if multi-line)
    date_part = s.split("\n")[0].strip()
    if not date_part:
        return None

    if "/" in date_part:
        parts = date_part.split("/")
        if len(parts) == 3:
            try:
                d = date(int(parts[2][:4]), int(parts[0]), int(parts[1]))
                if d.year == 9999:
                    return None
                return d
            except (ValueError, IndexError):
                return None
    return None


def _parse_name_address_cell(cell) -> tuple[str, ScrapedAddress]:
    """Parse an IL table cell containing name and address separated by <br>.

    The cell's HTML structure uses <br> tags to separate logical parts:
        NAME<br>STREET<br>CITY STATE ZIP

    The city/state/zip portion may be whitespace-separated text nodes
    (not on one line), so we split by <br> tags rather than newlines.

    Accepts either a BS4 Tag element or a plain string (for testing).
    """
    # Handle plain string input (for unit tests)
    if isinstance(cell, str):
        lines = [ln.strip() for ln in cell.strip().split("\n") if ln.strip()]
    else:
        # Split at <br> tag boundaries to get logical lines
        lines = []
        current = []
        for child in cell.children:
            if getattr(child, "name", None) == "br":
                text = " ".join(current).strip()
                if text:
                    lines.append(text)
                current = []
            else:
                text = child.get_text() if hasattr(child, "get_text") else str(child)
                # Collapse whitespace within text nodes
                words = text.split()
                current.extend(words)
        # Don't forget the last segment after final <br>
        text = " ".join(current).strip()
        if text:
            lines.append(text)

    if not lines:
        return "", ScrapedAddress()

    name = lines[0]
    if len(lines) < 2:
        return name, ScrapedAddress()

    # Address lines: everything after the name
    addr_lines = lines[1:]

    # Last line contains city, state, zip: "FORSYTH IL 62535-0000"
    # or "CHICAGO IL 60613"
    last_line = addr_lines[-1]
    street_lines = addr_lines[:-1] if len(addr_lines) > 1 else []

    # Parse "CITY STATE ZIP" from last line
    city = None
    state = None
    zip_code = None

    match = re.match(r"^(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", last_line)
    if match:
        city = match.group(1).strip()
        state = match.group(2)
        zip_code = match.group(3)
    else:
        match = re.match(r"^(.+?)\s+([A-Z]{2})$", last_line)
        if match:
            city = match.group(1).strip()
            state = match.group(2)
        else:
            # Couldn't parse, treat as additional street line
            street_lines.append(last_line)

    line1 = street_lines[0] if len(street_lines) >= 1 else None
    line2 = street_lines[1] if len(street_lines) >= 2 else None

    return name, ScrapedAddress(line1=line1, line2=line2, city=city, state=state, zip=zip_code)


def parse_il_results(html: str) -> list[dict]:
    """Parse IL UCC search results HTML into filing dicts.

    Each result dict contains:
        filing_number, filing_date, debtor_name, debtor_address (ScrapedAddress),
        secured_party_name, secured_party_address (ScrapedAddress)

    The real portal table has 4 columns:
        File Number | Filing Date/Time | Name/Address | Secured Party
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    # Check for zero results
    text = soup.get_text()
    if "returned 0 results" in text.lower() or "0 results" in text.lower():
        return []

    results: list[dict] = []

    # Find the results table by title attribute (matches real portal)
    table = soup.find("table", {"title": "UCC Search Results"})
    if not table:
        # Fallback: find table with "File Number" header
        tables = soup.find_all("table")
        for t in tables:
            if "File Number" in t.get_text():
                table = t
                break

    if not table:
        return []

    rows = table.find_all("tr")
    for row in rows:
        cells = row.find_all("td")
        if len(cells) < 4:
            continue

        # Column 0: File Number (inside <a> link)
        link = cells[0].find("a")
        filing_number = link.get_text(strip=True) if link else cells[0].get_text(strip=True)
        if not filing_number or not any(c.isdigit() for c in filing_number):
            continue

        # Column 1: Filing Date/Time (date on first line, time on second)
        date_text = cells[1].get_text(separator="\n", strip=True)

        # Column 2: Debtor Name/Address (name first, then address lines via <br>)
        debtor_name, debtor_addr = _parse_name_address_cell(cells[2])

        # Column 3: Secured Party Name/Address (same format)
        sp_name, sp_addr = _parse_name_address_cell(cells[3])

        results.append({
            "filing_number": filing_number,
            "filing_date": date_text,
            "debtor_name": debtor_name,
            "debtor_address": debtor_addr,
            "secured_party_name": sp_name,
            "secured_party_address": sp_addr,
        })

    return results


def _build_scraped_filings(results: list[dict]) -> list[ScrapedFiling]:
    """Convert parsed result dicts into ScrapedFiling objects."""
    filings = []
    for r in results:
        debtors = []
        debtor_name = r.get("debtor_name", "")
        if debtor_name:
            debtors.append(
                ScrapedParty(
                    name=debtor_name,
                    name_type="organization",
                    organization_name=debtor_name,
                    address=r.get("debtor_address", ScrapedAddress()),
                )
            )

        secured = []
        sp_name = r.get("secured_party_name", "")
        if sp_name:
            secured.append(
                ScrapedParty(
                    name=sp_name,
                    name_type="organization",
                    organization_name=sp_name,
                    address=r.get("secured_party_address", ScrapedAddress()),
                )
            )

        filings.append(
            ScrapedFiling(
                jurisdiction="IL",
                filing_number=r.get("filing_number", ""),
                filing_type="initial",
                filing_category="ucc",
                filing_date=_parse_date_il(r.get("filing_date")),
                status="active",
                source_url=PORTAL_URL,
                raw_data={k: v for k, v in r.items() if not isinstance(v, ScrapedAddress)},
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
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = "Organization-only browser enumeration; individual debtor coverage is not implemented."
    enumeration_strategy = "browser"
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

        Form flow: UCC Search radio → Search by Debtor Business Name radio →
        RA-9 radio → Organization Name textbox → Submit button.

        Returns raw HTML of the results page, or None on error.
        """
        try:
            # Navigate to search page
            await page.goto(PORTAL_URL)
            await human_delay(1000, 2000)

            # Step 1: Select "UCC Search" radio
            ucc_radio = page.get_by_role("radio", name="UCC Search")
            await ucc_radio.click()
            await human_delay(300, 600)

            # Step 2: Select "Search by Debtor Business Name"
            biz_radio = page.get_by_role("radio", name="Search by Debtor Business Name", exact=True)
            await biz_radio.click()
            await human_delay(300, 600)

            # Step 3: Select "RA - 9" (Revised Article 9)
            ra9_radio = page.get_by_role("radio", name="RA - 9", exact=True)
            await ra9_radio.click()
            await human_delay(300, 600)

            # Step 4: Type the search prefix into Organization Name field
            org_input = page.get_by_role("textbox", name="Organization Name required")
            await human_type(page, org_input, prefix)
            await human_delay(200, 400)

            # Step 5: Submit
            submit_btn = page.get_by_role("button", name="Submit")
            await submit_btn.click()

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
