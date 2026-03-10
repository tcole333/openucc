"""Mississippi UCC scraper — ASP.NET STAR portal at business.sos.ms.gov.

Data source: business.sos.ms.gov/star/ (free, public, no CAPTCHA)
  ASP.NET WebForms with Kendo UI. Three search types: standard, non-standard,
  file number. Non-standard search with StartsWith is best for bulk crawling.

Search results: file_number, filing_date, debtor name + address.
Filing chain detail (by GUID): all amendments, full party info with addresses.

Crawl strategy: Non-standard StartsWith prefix search (A-Z, AA-AZ if needed).
For each search result, follow filing chain link to get full details.
Dedup by filing number (initial filing). Uses curl_cffi for F5 BIG-IP WAF.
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
    ScrapedHistoryEntry,
    ScrapedParty,
)

logger = logging.getLogger(__name__)

PORTAL_BASE = "https://business.sos.ms.gov/star/portal/msbsd"
SEARCH_URL = f"{PORTAL_BASE}/page/uccSearch-nonstand/portal.aspx"
CHAIN_URL = f"{PORTAL_BASE}/page/uccSearch-filingchain/portal.aspx"
DOMAIN = "https://business.sos.ms.gov"

SEARCH_GRID_ID = "ctl00_ContentPlaceHolder1_PortalPageControl1_ctl24_SearchResults1_SearchResultsGridView"
ALPHABET = list(string.ascii_uppercase)

FILING_TYPE_MAP = {
    "ucc1 - financing statement": "initial",
    "ucc1 - public finance": "initial",
    "ucc1 - manufactured home": "initial",
    "ucc3 - amendment": "amendment",
    "ucc3 - amendment continuation": "continuation",
    "ucc3 - amendment parties": "amendment",
    "ucc3 - amendment termination": "termination",
    "ucc3 - assignment": "assignment",
    "ucc5 - correction statement": "correction",
}

FILING_CATEGORY_MAP = {
    "ucc1 - financing statement": "ucc",
    "ucc1 - public finance": "ucc",
    "ucc1 - manufactured home": "ucc",
    "ucc3 - amendment": "ucc",
    "ucc3 - amendment continuation": "ucc",
    "ucc3 - amendment parties": "ucc",
    "ucc3 - amendment termination": "ucc",
    "ucc3 - assignment": "ucc",
    "ucc5 - correction statement": "ucc",
}


def _get_bs4():
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup
    except ImportError as e:
        raise ImportError(
            "beautifulsoup4 is required for the MS scraper. "
            "Install it with: uv pip install openucc[scrape]"
        ) from e


def _parse_date_ms(s: str | None) -> date | None:
    """Parse MS date: 'M/D/YYYY' or 'MM/DD/YYYY H:MM AM'."""
    if not s or not s.strip():
        return None
    s = s.strip()
    for _fmt in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y"):
        try:
            dt = datetime.strptime(s.split(" ")[0] if " " in s and ":" in s else s, "%m/%d/%Y")
            if dt.year >= 9999:
                return None
            return dt.date()
        except ValueError:
            continue
    return None


def _parse_address_ms(addr: str) -> ScrapedAddress:
    """Parse MS comma-separated address: '417 20TH ST N, BIRMINGHAM, AL, 35203'."""
    if not addr or addr.strip() in ("", ", , ,", ", , , "):
        return ScrapedAddress()

    parts = [p.strip() for p in addr.split(",")]
    address = ScrapedAddress()
    if len(parts) >= 1 and parts[0]:
        address.line1 = parts[0]
    if len(parts) >= 2 and parts[1]:
        address.city = parts[1]
    if len(parts) >= 3 and parts[2]:
        address.state = parts[2]
    if len(parts) >= 4 and parts[3]:
        address.zip = parts[3]
    return address


def _extract_aspnet_fields(html: str) -> dict[str, str]:
    """Extract ASP.NET form fields."""
    fields = {}
    for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION",
                  "__VIEWSTATEENCRYPTED"):
        m = re.search(rf'name="{name}"[^>]*value="([^"]*)"', html)
        if m:
            fields[name] = m.group(1)
        else:
            # Some fields have empty value=""
            m = re.search(rf'name="{name}"[^>]*/>', html)
            if m:
                fields[name] = ""
    return fields


def parse_search_results(html: str) -> list[dict]:
    """Parse MS non-standard search results.

    Returns list of dicts: file_number, filing_date, name, filing_chain_id.
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    table = soup.find("table", id=SEARCH_GRID_ID)
    if not table:
        return []

    results = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 3:
            continue

        # Col 0: file number (with link), Col 1: filing date, Col 2: name/address
        link = cells[0].find("a")
        if not link:
            continue

        file_number = link.get_text(strip=True)
        if not file_number:
            continue

        # Extract GUID from filing chain link
        href = link.get("href", "")
        chain_id = None
        m = re.search(r'Id=([a-f0-9-]+)', href, re.I)
        if m:
            chain_id = m.group(1)

        # Filing date from span
        date_span = cells[1].find("span")
        filing_date = date_span.get_text(strip=True) if date_span else ""

        # Name from bold in third cell
        name_tag = cells[2].find("b")
        name = name_tag.get_text(strip=True) if name_tag else ""

        results.append({
            "file_number": file_number,
            "filing_date": filing_date,
            "name": name,
            "filing_chain_id": chain_id,
        })

    return results


def parse_filing_chain(html: str) -> dict:
    """Parse MS filing chain detail page.

    Returns dict: filing_type, filings (list of filing dicts with parties).
    """
    beautiful_soup = _get_bs4()
    soup = beautiful_soup(html, "lxml")

    result = {"filing_type": None, "filings": []}

    # Overall filing type
    type_label = soup.find(id=re.compile(r'filingTypeLabel$'))
    if type_label:
        result["filing_type"] = type_label.get_text(strip=True)

    # Find all filing entries in the repeater
    file_labels = soup.find_all(id=re.compile(r'uccFilingRepeater_ctl\d+_fileNumberLabel'))

    for fl in file_labels:
        # Extract the control prefix (e.g., ctl01)
        m = re.search(r'(uccFilingRepeater_ctl\d+)', fl.get("id", ""))
        if not m:
            continue
        prefix = m.group(1)

        file_number = fl.get_text(strip=True)

        # Filing date
        date_el = soup.find(id=re.compile(rf'{prefix}_filingDateFiled'))
        filing_date = date_el.get_text(strip=True) if date_el else ""

        # Filing type
        type_el = soup.find(id=re.compile(rf'{prefix}_filingTypeLabel'))
        filing_type = type_el.get_text(strip=True) if type_el else ""

        # Lapse date
        lapse_el = soup.find(id=re.compile(rf'{prefix}_filingLapseDateLabel'))
        lapse_date = lapse_el.get_text(strip=True) if lapse_el else ""

        # Parse parties from uccNamesRepeater
        parties = []
        name_labels = soup.find_all(
            id=re.compile(rf'{prefix}_uccNamesRepeater_ctl\d+_NameLabel')
        )
        for nl in name_labels:
            nm = re.search(r'(uccNamesRepeater_ctl\d+)', nl.get("id", ""))
            if not nm:
                continue
            name_prefix = nm.group(1)

            party_name = nl.get_text(strip=True)

            # Record type (Debtor, SecuredParty, Assignor)
            type_span = soup.find(
                id=re.compile(rf'{prefix}_{name_prefix}_recordTypeLabel')
            )
            record_type = type_span.get_text(strip=True) if type_span else ""

            # Address
            addr_span = soup.find(
                id=re.compile(rf'{prefix}_{name_prefix}_mailAddressLabel')
            )
            address = addr_span.get_text(strip=True) if addr_span else ""

            parties.append({
                "record_type": record_type,
                "name": party_name,
                "address": address,
            })

        filing_entry = {
            "file_number": file_number,
            "filing_date": filing_date,
            "filing_type": filing_type,
            "lapse_date": lapse_date,
            "parties": parties,
        }
        result["filings"].append(filing_entry)

    return result


def _build_scraped_filing(chain: dict) -> ScrapedFiling | None:
    """Build ScrapedFiling from a parsed filing chain.

    Uses the initial (first) filing for core data, aggregates parties from all filings.
    """
    filings = chain.get("filings", [])
    if not filings:
        return None

    initial = filings[0]
    file_number = initial["file_number"]
    filing_type_raw = initial.get("filing_type", "")
    filing_type_lower = filing_type_raw.lower()

    filing_type = FILING_TYPE_MAP.get(filing_type_lower, "initial")
    filing_category = FILING_CATEGORY_MAP.get(filing_type_lower, "ucc")
    filing_date = _parse_date_ms(initial.get("filing_date"))
    lapse_date = _parse_date_ms(initial.get("lapse_date"))

    # Determine status from filing chain
    status = "active"
    for f in filings:
        ft = (f.get("filing_type") or "").lower()
        if "termination" in ft:
            status = "terminated"
            break

    # If lapsed
    if lapse_date and lapse_date < date.today():
        status = "lapsed"

    # Build parties from initial filing
    debtors = []
    secured_parties = []
    for p in initial.get("parties", []):
        record_type = (p.get("record_type") or "").lower()
        name = p.get("name", "")
        if not name:
            continue

        address = _parse_address_ms(p.get("address", ""))
        party = ScrapedParty(
            name=name,
            name_type="organization",
            organization_name=name,
            address=address,
        )

        if record_type == "debtor":
            debtors.append(party)
        elif record_type in ("securedparty", "secured party"):
            secured_parties.append(party)

    # Build history from amendment filings
    history = []
    for f in filings[1:]:
        ft_raw = f.get("filing_type", "")
        ft_lower = ft_raw.lower()
        action_type = FILING_TYPE_MAP.get(ft_lower, ft_lower)

        history.append(ScrapedHistoryEntry(
            action_type=action_type,
            action_date=_parse_date_ms(f.get("filing_date")),
            action_filing_number=f.get("file_number"),
            description=ft_raw,
        ))

    return ScrapedFiling(
        jurisdiction="MS",
        filing_number=file_number,
        filing_type=filing_type,
        filing_type_detail=filing_type_raw,
        filing_category=filing_category,
        filing_date=filing_date,
        lapse_date=lapse_date,
        status=status,
        debtors=debtors,
        secured_parties=secured_parties,
        history=history,
        source_url=f"{CHAIN_URL}",
        raw_data=chain,
    )


@register_scraper
class MississippiScraper(BaseScraper):
    """Mississippi UCC scraper — STAR portal with non-standard search."""

    jurisdiction = "MS"
    tier = 2
    data_source_type = "web_scrape"
    implementation_status = "experimental"
    coverage_level = "partial"
    coverage_notes = "Organization-name prefix enumeration only; individual debtor coverage is not implemented."
    enumeration_strategy = "prefix"
    rate_limit_seconds = 3.0  # STAR portal can be slow

    def __init__(self) -> None:
        self._aspnet_fields: dict[str, str] = {}
        rate_limiter.set_interval(DOMAIN, self.rate_limit_seconds)

    async def _init_session(self, session) -> bool:
        """Load the non-standard search page."""
        resp = await tls_request(session, "GET", SEARCH_URL, domain=DOMAIN)
        if resp.status_code != 200:
            logger.error("[MS] Failed to load search: HTTP %d", resp.status_code)
            return False

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        logger.info("[MS] Session initialized")
        return True

    async def _search_org(self, session, org_name: str) -> str | None:
        """Submit non-standard org search with StartsWith match."""
        form_data = {
            **self._aspnet_fields,
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$SearchBy": "OrganizationRadioButton",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$MatchType": "MatchStartingWithRadioButton",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$OrganizationNameTextBox": org_name,
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$LastNameTextBox": "",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$FirstNameTextBox": "",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$MiddleNameTextBox": "",
            "ctl00$ContentPlaceHolder1$PortalPageControl1$ctl24$SearchButton": "Search",
        }

        resp = await tls_request(
            session, "POST", SEARCH_URL, domain=DOMAIN, data=form_data,
        )
        if resp.status_code != 200:
            logger.error("[MS] Search failed: HTTP %d", resp.status_code)
            return None

        self._aspnet_fields = _extract_aspnet_fields(resp.text)
        return resp.text

    async def _get_filing_chain(self, session, chain_id: str) -> dict | None:
        """Fetch and parse a filing chain detail page."""
        url = f"{CHAIN_URL}?Id={chain_id}"
        resp = await tls_request(session, "GET", url, domain=DOMAIN)
        if resp.status_code != 200:
            logger.error("[MS] Chain fetch failed: HTTP %d for %s", resp.status_code, chain_id)
            return None

        return parse_filing_chain(resp.text)

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Crawl MS UCC filings via alphabetical prefix search."""
        seen: set[str] = set()
        total = 0

        async with tls_session(timeout=60) as session:
            if not await self._init_session(session):
                return

            queue: list[str] = list(ALPHABET)

            while queue:
                prefix = queue.pop(0)
                logger.info("[MS] Searching prefix '%s'...", prefix)

                html = await self._search_org(session, prefix)
                if not html:
                    continue

                if "NO RESULTS FOUND" in html:
                    logger.info("[MS] Prefix '%s': no results", prefix)
                    # Re-init session for next search
                    await self._init_session(session)
                    continue

                results = parse_search_results(html)
                logger.info("[MS] Prefix '%s': %d results", prefix, len(results))

                for r in results:
                    fn = r["file_number"]
                    if fn in seen:
                        continue
                    seen.add(fn)

                    chain_id = r.get("filing_chain_id")
                    if not chain_id:
                        continue

                    chain = await self._get_filing_chain(session, chain_id)
                    if not chain:
                        continue

                    filing = _build_scraped_filing(chain)
                    if filing:
                        total += 1
                        yield filing

                # Re-init for next search (ASP.NET session state)
                await self._init_session(session)

            logger.info("[MS] Crawl complete: %d unique filings", total)

    async def health_check(self) -> bool:
        """Check if the MS portal is accessible."""
        try:
            async with tls_session(timeout=15) as session:
                resp = await tls_request(
                    session, "GET", f"{PORTAL_BASE}/portal.aspx",
                    domain=DOMAIN,
                    rate_limit=False,
                )
                return resp.status_code == 200
        except Exception:
            logger.exception("[MS] Health check failed")
            return False
