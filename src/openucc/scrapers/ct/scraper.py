"""Connecticut UCC scraper — flat denormalized Socrata dataset.

Dataset: xfev-8smz on data.ct.gov (~831K records)
Format: One row = filing + one debtor + one secured party
No collateral descriptions available.
"""
import logging
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.registry import register_scraper
from openucc.scrapers.socrata import SocrataScraper
from openucc.scrapers.types import ScrapedAddress, ScrapedFiling, ScrapedParty

logger = logging.getLogger(__name__)

FILING_TYPE_MAP = {
    "ORIG FIN STMT": "initial",
    "AMENDMENT": "amendment",
    "CONTINUATION": "continuation",
    "RELEASE ORIG": "release",
    "TERMINATION": "termination",
    "ASSIGNMENT": "assignment",
    "CORRECTION": "correction",
}

CATEGORY_MAP = {
    "OFS": "ucc",
    "IRS": "irs_lien",
    "Municipal": "municipal_lien",
    "Labor": "state_lien",
    "Vessel": "vessel_lien",
    "State": "state_lien",
    "Tran Util": "ucc",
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


def _build_name(row: dict, prefix: str) -> str:
    """Build display name from CT's mutually exclusive name fields."""
    org = (row.get(f"{prefix}_nm_bus") or "").strip()
    if org:
        return org
    parts = [
        (row.get(f"{prefix}_nm_first") or "").strip(),
        (row.get(f"{prefix}_nm_middle") or "").strip(),
        (row.get(f"{prefix}_nm_last") or "").strip(),
        (row.get(f"{prefix}_nm_suffix") or "").strip(),
    ]
    return " ".join(p for p in parts if p)


def _build_party(row: dict, prefix: str) -> ScrapedParty | None:
    name = _build_name(row, prefix)
    if not name:
        return None
    org = (row.get(f"{prefix}_nm_bus") or "").strip()
    return ScrapedParty(
        name=name,
        name_type="organization" if org else "individual",
        first_name=(row.get(f"{prefix}_nm_first") or "").strip() or None,
        middle_name=(row.get(f"{prefix}_nm_middle") or "").strip() or None,
        last_name=(row.get(f"{prefix}_nm_last") or "").strip() or None,
        suffix=(row.get(f"{prefix}_nm_suffix") or "").strip() or None,
        organization_name=org or None,
        address=ScrapedAddress(
            line1=(row.get(f"{prefix}_ad_str1") or "").strip() or None,
            line2=(row.get(f"{prefix}_ad_str2") or "").strip() or None,
            city=(row.get(f"{prefix}_ad_city") or "").strip() or None,
            state=(row.get(f"{prefix}_ad_state") or "").strip() or None,
            zip=(row.get(f"{prefix}_ad_zip") or "").strip() or None,
        ),
    )


@register_scraper
class ConnecticutScraper(SocrataScraper):
    jurisdiction = "CT"
    tier = 1
    base_url = "https://data.ct.gov"
    dataset_ids = {"filings": "xfev-8smz"}

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        async for filing in self._fetch_filings():
            yield filing

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        where = f"dt_accept >= '{since.isoformat()}'"
        async for filing in self._fetch_filings(where=where):
            yield filing

    async def _fetch_filings(self, where: str | None = None) -> AsyncIterator[ScrapedFiling]:
        """CT is denormalized: each row has one debtor + one secured party.
        We group by filing_number to merge parties onto a single filing."""
        filings: dict[str, ScrapedFiling] = {}
        seen_debtors: dict[str, set[str]] = {}
        seen_secured: dict[str, set[str]] = {}

        async for row in self._paginate(self.dataset_ids["filings"], where=where):
            fn = (row.get("id_ucc_flng_nbr") or "").strip()
            if not fn:
                continue

            if fn not in filings:
                raw_type = (row.get("cd_flng_type") or "").strip()
                raw_category = (row.get("tx_lien_descript") or "").strip()
                filings[fn] = ScrapedFiling(
                    jurisdiction="CT",
                    filing_number=fn,
                    filing_type=FILING_TYPE_MAP.get(raw_type, raw_type.lower() if raw_type else None),
                    filing_type_detail=raw_type or None,
                    filing_category=CATEGORY_MAP.get(raw_category, raw_category.lower() if raw_category else None),
                    filing_date=_parse_date(row.get("dt_accept")),
                    lapse_date=_parse_date(row.get("dt_lapse")),
                    status=(row.get("lien_status") or "active").lower(),
                    original_filing_number=(row.get("id_lien_flng_nbr") or "").strip() or None,
                    source_url=f"https://data.ct.gov/resource/xfev-8smz.json?id_ucc_flng_nbr={fn}",
                    raw_data=row,
                )
                seen_debtors[fn] = set()
                seen_secured[fn] = set()

            filing = filings[fn]

            debtor = _build_party(row, "debtor")
            if debtor and debtor.name not in seen_debtors[fn]:
                filing.debtors.append(debtor)
                seen_debtors[fn].add(debtor.name)

            sp = _build_party(row, "sec_party")
            if sp and sp.name not in seen_secured[fn]:
                filing.secured_parties.append(sp)
                seen_secured[fn].add(sp.name)

        logger.info(f"[CT] Grouped into {len(filings):,} unique filings")
        for filing in filings.values():
            yield filing
