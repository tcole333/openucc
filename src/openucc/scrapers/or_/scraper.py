"""Oregon UCC scraper — flat Socrata dataset with party_type rows.

Dataset: snfi-f79b on data.oregon.gov (~5K records, monthly)
Format: Separate rows for debtors (DB) and secured parties (SP), distinguished by party_type.
"""
import logging
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.registry import register_scraper
from openucc.scrapers.socrata import SocrataScraper
from openucc.scrapers.types import ScrapedAddress, ScrapedFiling, ScrapedParty

logger = logging.getLogger(__name__)

CATEGORY_MAP = {
    "UCC": "ucc",
    "EFS": "efs",
}


def _parse_date(val: str | None) -> date | None:
    if not val:
        return None
    try:
        d = date.fromisoformat(val[:10])
        if d.year == 9999:
            return None
        return d
    except ValueError:
        return None


def _extract_image_url(val) -> str | None:
    """Extract URL from Socrata URL field (dict with 'url' key) or plain string."""
    if isinstance(val, dict):
        return val.get("url") or None
    if isinstance(val, str):
        return val.strip() or None
    return None


def _parse_filing_number(raw: str) -> tuple[str, str | None]:
    """Oregon file_number may include amendment suffix (e.g. '62226-11').
    Returns (base_number, original_file_number)."""
    raw = raw.strip()
    if "-" in raw:
        parts = raw.split("-", 1)
        return raw, parts[0]
    return raw, None


@register_scraper
class OregonScraper(SocrataScraper):
    jurisdiction = "OR"
    tier = 1
    implementation_status = "validated"
    coverage_level = "full"
    coverage_notes = "Monthly Socrata export with debtor and secured-party rows plus image links."
    supports_incremental = True
    supports_individual_debtors = True
    validation_level = "end_to_end"
    base_url = "https://data.oregon.gov"
    dataset_ids = {"filings": "snfi-f79b"}

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        async for filing in self._fetch_filings():
            yield filing

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        where = f"filing_date >= '{since.isoformat()}'"
        async for filing in self._fetch_filings(where=where):
            yield filing

    async def _fetch_filings(self, where: str | None = None) -> AsyncIterator[ScrapedFiling]:
        """OR has party_type rows — group by file_number, split DB/SP."""
        filings: dict[str, ScrapedFiling] = {}
        seen_debtors: dict[str, set[str]] = {}
        seen_secured: dict[str, set[str]] = {}

        async for row in self._paginate(self.dataset_ids["filings"], where=where):
            raw_fn = (row.get("file_number") or "").strip()
            if not raw_fn:
                continue

            fn, derived_original = _parse_filing_number(raw_fn)
            explicit_original = (row.get("original_file_number") or "").strip() or None

            if fn not in filings:
                raw_category = (row.get("lien_type") or "").strip()
                filings[fn] = ScrapedFiling(
                    jurisdiction="OR",
                    filing_number=fn,
                    filing_type=(row.get("file_type") or "").strip().lower() or None,
                    filing_category=CATEGORY_MAP.get(raw_category, raw_category.lower() if raw_category else None),
                    filing_date=_parse_date(row.get("filing_date")),
                    lapse_date=_parse_date(row.get("lapse_date")),
                    status="active",
                    original_filing_number=explicit_original or derived_original,
                    image_url=_extract_image_url(row.get("image_link")),
                    source_url=f"https://data.oregon.gov/resource/snfi-f79b.json?file_number={raw_fn}",
                    raw_data={
                        "filing": row,
                        "debtors": [],
                        "secured_parties": [],
                        "collateral": [],
                        "history": [],
                    },
                )
                seen_debtors[fn] = set()
                seen_secured[fn] = set()

            party_type = (row.get("party_type") or "").strip().upper()
            entity_type = (row.get("entity_type") or "").strip().upper()
            entity_name = (row.get("entity") or "").strip()

            if not entity_name:
                continue

            party = ScrapedParty(
                name=entity_name,
                name_type="organization" if entity_type == "ORG" else "individual",
                organization_name=entity_name if entity_type == "ORG" else None,
                address=ScrapedAddress(
                    line1=(row.get("mail_addr_1") or "").strip() or None,
                    line2=(row.get("mail_addr_2") or "").strip() or None,
                    city=(row.get("city_descr") or "").strip() or None,
                    state=(row.get("st_cd_txt") or "").strip() or None,
                    zip=(row.get("zip_code_txt") or "").strip() or None,
                    country=(row.get("cntry_cd_txt") or "US").strip(),
                ),
            )

            filing = filings[fn]
            if party_type == "DB" and entity_name not in seen_debtors[fn]:
                filing.debtors.append(party)
                filing.raw_data["debtors"].append(row)
                seen_debtors[fn].add(entity_name)
            elif party_type == "SP" and entity_name not in seen_secured[fn]:
                filing.secured_parties.append(party)
                filing.raw_data["secured_parties"].append(row)
                seen_secured[fn].add(entity_name)

        logger.info(f"[OR] Grouped into {len(filings):,} unique filings")
        for filing in filings.values():
            yield filing
