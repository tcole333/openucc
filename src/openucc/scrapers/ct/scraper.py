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


def _extract_prefixed_fragment(row: dict, prefix: str) -> dict:
    return {
        key: value
        for key, value in row.items()
        if key.startswith(f"{prefix}_")
    }


@register_scraper
class ConnecticutScraper(SocrataScraper):
    jurisdiction = "CT"
    tier = 1
    implementation_status = "validated"
    coverage_level = "full"
    coverage_notes = "Flat statewide Socrata dataset with party-level source fragments and real incremental filtering."
    supports_incremental = True
    supports_individual_debtors = True
    validation_level = "end_to_end"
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
        current_filing: ScrapedFiling | None = None
        current_number: str | None = None
        seen_debtors: set[str] = set()
        seen_secured: set[str] = set()
        yielded = 0

        async for row in self._paginate(
            self.dataset_ids["filings"],
            where=where,
            order_by="id_ucc_flng_nbr, :id",
        ):
            fn = (row.get("id_ucc_flng_nbr") or "").strip()
            if not fn:
                continue

            if fn != current_number:
                if current_filing is not None:
                    yielded += 1
                    yield current_filing

                raw_type = (row.get("cd_flng_type") or "").strip()
                raw_category = (row.get("tx_lien_descript") or "").strip()
                current_filing = ScrapedFiling(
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
                    raw_data={
                        "filing": row,
                        "debtors": [],
                        "secured_parties": [],
                        "collateral": [],
                        "history": [],
                    },
                )
                current_number = fn
                seen_debtors = set()
                seen_secured = set()

            debtor = _build_party(row, "debtor")
            if debtor and debtor.name not in seen_debtors:
                current_filing.debtors.append(debtor)
                current_filing.raw_data["debtors"].append(_extract_prefixed_fragment(row, "debtor"))
                seen_debtors.add(debtor.name)

            sp = _build_party(row, "sec_party")
            if sp and sp.name not in seen_secured:
                current_filing.secured_parties.append(sp)
                current_filing.raw_data["secured_parties"].append(_extract_prefixed_fragment(row, "sec_party"))
                seen_secured.add(sp.name)

        if current_filing is not None:
            yielded += 1
            yield current_filing

        logger.info(f"[CT] Grouped into {yielded:,} unique filings")
