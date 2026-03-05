"""New York UCC scraper — HTML parsing via Standard Debtor Search.

Data source: appext20.dos.ny.gov (free public portal, no authentication)
  Debtor search: POST /pls/ucc_public/web_inhouse_search.print_ucc1_list
  Filing lookup: GET  /pls/ucc_public/web_searches.file_num_search?p_filenum=...&p_year=...

The "NYS Standard Debtor Search" has no CAPTCHA and returns filing groups
with debtors, secured parties, filing details, and image links.

Crawl strategy: Alphabetical prefix search (A-Z, AA-ZZ, AAA-ZZZ, etc.)
to enumerate debtor names. Results are capped at 10 per query; when a
prefix hits the cap, it is subdivided with longer prefixes. Deduplication
by filing number across all searches.

Filing numbers are 15-digit: YYYYMMDD + 7-digit sequence.
"""

import asyncio
import logging
import string
from collections.abc import AsyncIterator
from datetime import date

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

BASE_URL = "https://appext20.dos.ny.gov/pls/ucc_public"
DOMAIN = "https://appext20.dos.ny.gov"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Referer": f"{BASE_URL}/web_search.inhouse_search",
    "Origin": DOMAIN,
}

MAX_RETRIES = 3
MAX_RESULTS_PER_QUERY = 10
ALPHABET = list(string.ascii_uppercase)
# Filing type normalization
FILING_TYPE_MAP = {
    "financing statement": "initial",
    "financing statement amendment": "amendment",
    "continuation": "continuation",
    "termination": "termination",
    "assignment": "assignment",
    "correction": "correction",
    "amendment": "amendment",
}


def _get_bs4():
    """Import beautifulsoup4 with helpful error message."""
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the NY scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_ny(s: str | None) -> date | None:
    """Parse NY date format: MM/DD/YYYY."""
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


def _parse_address_ny(s: str | None) -> ScrapedAddress:
    """Parse NY address format: 'STREET, CITY, ST ZIP, COUNTRY' or variations.

    Examples:
      '126 WATER ST, FREWSBURG, NY 14738, USA'
      '919 THIRD AVENUE, NEW YORK, NY 10022, USA'
      'C/O WINICK & RICH, 919 THIRD AVENUE, NEW YORK, NY 10022, USA'
      '915 E SECOND ST, JAMESTOWN, NY, USA'
    """
    if not s:
        return ScrapedAddress()
    s = s.strip()
    if not s:
        return ScrapedAddress()

    parts = [p.strip() for p in s.split(",")]
    if len(parts) < 2:
        return ScrapedAddress(line1=s)

    # Last part is typically country
    country = "US"
    if parts[-1].strip() in ("USA", "US", "CAN", "CA"):
        country = parts.pop().strip()
        if country in ("USA", "US"):
            country = "US"

    if not parts:
        return ScrapedAddress(country=country)

    # Second-to-last part should be "ST ZIP" or "ST"
    state = None
    zip_code = None
    if parts:
        last = parts[-1].strip()
        tokens = last.split()
        if len(tokens) >= 2 and len(tokens[0]) == 2 and tokens[0].isalpha():
            state = tokens[0].upper()
            zip_code = tokens[1]
            parts.pop()
        elif len(tokens) == 1 and len(tokens[0]) == 2 and tokens[0].isalpha():
            state = tokens[0].upper()
            parts.pop()

    # Next-to-last is city
    city = None
    if parts:
        city = parts.pop().strip() or None

    # Remaining parts are address lines
    line1 = None
    line2 = None
    if len(parts) >= 1:
        line1 = parts[0].strip() or None
    if len(parts) >= 2:
        line2 = ", ".join(p.strip() for p in parts[1:]) or None

    return ScrapedAddress(
        line1=line1,
        line2=line2,
        city=city,
        state=state,
        zip=zip_code,
        country=country,
    )


def parse_search_results(html: str) -> list[dict]:
    """Parse NY UCC search results HTML into a list of filing group dicts.

    Each filing group contains:
      - debtors: list of {name, address_raw}
      - secured_parties: list of {name, address_raw}
      - filings: list of {filing_number, file_date, lapse_date, filing_type, pages, image_url}
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    # Check for "No records found"
    if "No records found" in soup.get_text():
        return []

    results: list[dict] = []

    # Each filing group is in <table border="1" width="98%" align="CENTER">
    outer_tables = soup.find_all("table", attrs={"border": "1", "width": "98%"})

    for outer in outer_tables:
        inner_tables = outer.find_all("table", recursive=False)
        if not inner_tables:
            # Try finding tables within the nested td
            td = outer.find("td")
            if td:
                inner_tables = td.find_all("table", recursive=False)
        if len(inner_tables) < 2:
            continue

        party_table = inner_tables[0]
        filing_table = inner_tables[1]

        group: dict = {"debtors": [], "secured_parties": [], "filings": []}

        # Parse parties from the party table
        current_type = None
        for row in party_table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue

            # Check if this row has a label (Debtor Names: / Secured Party Names:)
            label_cell = cells[1] if len(cells) > 1 else None
            if label_cell:
                label_text = label_cell.get_text(strip=True).lower()
                if "debtor" in label_text:
                    current_type = "debtor"
                elif "secured" in label_text:
                    current_type = "secured"

            # Extract name and address from the row
            if len(cells) >= 4:
                name = cells[2].get_text(strip=True)
                address_raw = cells[3].get_text(strip=True)
            elif len(cells) >= 3:
                name = cells[2].get_text(strip=True) if len(cells) > 2 else ""
                address_raw = ""
            else:
                continue

            if not name:
                continue

            party_info = {"name": name, "address_raw": address_raw}

            if current_type == "debtor":
                group["debtors"].append(party_info)
            elif current_type == "secured":
                group["secured_parties"].append(party_info)

        # Parse filings from the filing table
        for row in filing_table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 5:
                continue

            filing_number = cells[0].get_text(strip=True)
            if not filing_number or not filing_number[0].isdigit():
                continue

            file_date = cells[1].get_text(strip=True)
            lapse_date = cells[2].get_text(strip=True)
            filing_type = cells[3].get_text(strip=True)
            pages = cells[4].get_text(strip=True)

            image_url = None
            if len(cells) > 5:
                link = cells[5].find("a")
                if link and link.get("href"):
                    href = link["href"].strip()
                    if href and "NA" not in href:
                        image_url = f"https://appext20.dos.ny.gov{href}" if href.startswith("/") else href

            group["filings"].append(
                {
                    "filing_number": filing_number,
                    "file_date": file_date,
                    "lapse_date": lapse_date,
                    "filing_type": filing_type,
                    "pages": pages,
                    "image_url": image_url,
                }
            )

        if group["filings"]:
            results.append(group)

    return results


def _build_scraped_filing(group: dict) -> list[ScrapedFiling]:
    """Convert a parsed filing group dict into ScrapedFiling objects.

    Each filing row in the group becomes its own ScrapedFiling, sharing the
    same debtors and secured parties. The first filing is the initial;
    subsequent filings in the group are amendments/continuations referencing it.
    """
    debtors = []
    for d in group.get("debtors", []):
        name = d["name"]
        addr = _parse_address_ny(d.get("address_raw"))
        debtors.append(
            ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=addr,
            )
        )

    secured = []
    for sp in group.get("secured_parties", []):
        name = sp["name"]
        addr = _parse_address_ny(sp.get("address_raw"))
        secured.append(
            ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=addr,
            )
        )

    filings = []
    original_filing_number = None

    for i, f in enumerate(group.get("filings", [])):
        filing_number = f["filing_number"]
        filing_date = _parse_date_ny(f.get("file_date"))
        lapse_date = _parse_date_ny(f.get("lapse_date"))
        filing_type_detail = f.get("filing_type", "")
        filing_type = FILING_TYPE_MAP.get(filing_type_detail.lower(), filing_type_detail.lower())

        if i == 0:
            original_filing_number = filing_number

        filings.append(
            ScrapedFiling(
                jurisdiction="NY",
                filing_number=filing_number,
                filing_type=filing_type,
                filing_type_detail=filing_type_detail,
                filing_category="ucc",
                filing_date=filing_date,
                lapse_date=lapse_date,
                status="active",
                original_filing_number=original_filing_number if i > 0 else None,
                image_url=f.get("image_url"),
                source_url=f"{BASE_URL}/web_search.inhouse_search",
                raw_data={
                    "debtors": group.get("debtors", []),
                    "secured_parties": group.get("secured_parties", []),
                    "filing": f,
                },
                debtors=list(debtors),
                secured_parties=list(secured),
            )
        )

    return filings


@register_scraper
class NewYorkScraper(BaseScraper):
    """New York UCC scraper — HTML parsing via Standard Debtor Search."""

    jurisdiction = "NY"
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
                timeout=30.0,
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _request(self, url: str, *, method: str = "GET", data: dict | None = None) -> str | None:
        """Make HTTP request with rate limiting and retry on 429/503."""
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
                    logger.warning("[NY] HTTP %d on %s, waiting %ds (retry %d)", status, url, wait, retry + 1)
                    await asyncio.sleep(wait)
                    continue
                logger.error("[NY] HTTP %d for %s", status, url)
                return None
            except httpx.RequestError as e:
                logger.error("[NY] Request error for %s: %s", url, e)
                return None

        return None

    async def _search_debtor(self, name: str) -> str | None:
        """Search debtors via the Standard Debtor Search (no CAPTCHA)."""
        url = f"{BASE_URL}/web_inhouse_search.print_ucc1_list"
        form_data = {
            "p_name": name,
            "p_last": "",
            "p_first": "",
            "p_middle": "",
            "p_suffix": "",
            "p_city": "",
            "p_state": "",
            "p_lapsed": "1",  # All Filings (lapsed + unlapsed)
            "p_filetype": "ALL",
        }
        return await self._request(url, method="POST", data=form_data)

    async def _search_filing_number(self, filing_number: str) -> str | None:
        """Look up a specific filing by number."""
        year = filing_number[:4] if len(filing_number) >= 4 else "2024"
        url = f"{BASE_URL}/web_searches.file_num_search?p_filenum={filing_number}&p_year={year}"
        return await self._request(url)

    def _generate_prefixes(self, max_depth: int = 3) -> list[str]:
        """Generate alphabetical prefixes for enumeration: A-Z, AA-ZZ, AAA-ZZZ."""
        prefixes = []
        for c in ALPHABET:
            prefixes.append(c)
        if max_depth >= 2:
            for c1 in ALPHABET:
                for c2 in ALPHABET:
                    prefixes.append(c1 + c2)
        if max_depth >= 3:
            for c1 in ALPHABET:
                for c2 in ALPHABET:
                    for c3 in ALPHABET:
                        prefixes.append(c1 + c2 + c3)
        return prefixes

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl NY UCC filings via alphabetical debtor name prefix search."""
        seen_filing_numbers: set[str] = set()
        total_yielded = 0

        # Start with single-letter prefixes; subdivide as needed
        queue: list[str] = list(ALPHABET)

        try:
            while queue:
                prefix = queue.pop(0)
                logger.info("[NY] Searching prefix '%s'...", prefix)

                html = await self._search_debtor(prefix)
                if not html:
                    continue

                groups = parse_search_results(html)
                logger.info("[NY] Prefix '%s': %d filing groups", prefix, len(groups))

                # If we hit the result cap, subdivide this prefix
                if len(groups) >= MAX_RESULTS_PER_QUERY and len(prefix) < 4:
                    subdivided = [prefix + c for c in ALPHABET]
                    queue = subdivided + queue
                    logger.info("[NY] Prefix '%s' hit cap, subdividing to %d sub-prefixes", prefix, len(subdivided))
                    continue

                for group in groups:
                    for filing in _build_scraped_filing(group):
                        if filing.filing_number in seen_filing_numbers:
                            continue
                        seen_filing_numbers.add(filing.filing_number)
                        total_yielded += 1
                        yield filing

            logger.info("[NY] Crawl complete: %d unique filings", total_yielded)
        finally:
            await self.close()

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        """Fetch filings updated since a date. Filters fetch_all by filing_date."""
        async for filing in self.fetch_all():
            if filing.filing_date and filing.filing_date >= since:
                yield filing

    async def health_check(self) -> bool:
        """Check if the NY UCC portal is accessible."""
        try:
            html = await self._request(f"{BASE_URL}/web_search.main_frame")
            await self.close()
            return html is not None and "UCC" in html
        except Exception:
            logger.exception("[NY] Health check failed")
            return False
