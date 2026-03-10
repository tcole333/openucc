"""Colorado UCC scraper — 4 normalized Socrata datasets joined on fileid.

Datasets on data.colorado.gov:
  Transactions: wffy-3uut (2.5M+)
  Debtors:      8upq-58vz (1.9M+)
  Secured:      ap62-sav4 (2M+)
  Collateral:   4am6-w6u4 (1.6M+)
"""
import logging
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.registry import register_scraper
from openucc.scrapers.socrata import SocrataScraper
from openucc.scrapers.types import (
    ScrapedAddress,
    ScrapedCollateral,
    ScrapedFiling,
    ScrapedParty,
)

logger = logging.getLogger(__name__)
HYDRATION_CHUNK_SIZE = 250

FILING_TYPE_MAP = {
    "initial filing": "initial",
    "amendment": "amendment",
    "continuation": "continuation",
    "termination": "termination",
    "correction": "correction",
    "assignment": "assignment",
}

CATEGORY_MAP = {
    "ucc": "ucc",
    "lien_hosp": "hospital_lien",
    "lien_irs": "irs_lien",
    "lien_state": "state_lien",
    "efs": "efs",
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


def _is_truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"true", "1", "yes"}


def _derive_status(row: dict) -> str:
    if _is_truthy(row.get("terminationflag")):
        return "terminated"
    lapse = _parse_date(row.get("lapsedate"))
    if lapse and lapse < date.today():
        return "lapsed"
    return "active"


def _fileid_where(fileids: list[str]) -> str:
    escaped = ", ".join("'" + fileid.replace("'", "''") + "'" for fileid in fileids)
    return f"fileid IN ({escaped})"


def _clean_name_part(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if set(cleaned) <= {"-"}:
        return None
    return cleaned


def _normalize_country(value: str | None) -> str:
    cleaned = _clean_name_part(value)
    if not cleaned:
        return "US"
    if cleaned.lower() in {"united states", "united states of america", "usa"}:
        return "US"
    return cleaned[:5]


def _build_name_from_parts(
    first_name: str | None,
    middle_name: str | None,
    last_name: str | None,
    suffix: str | None,
) -> str | None:
    parts = [
        _clean_name_part(first_name),
        _clean_name_part(middle_name),
        _clean_name_part(last_name),
        _clean_name_part(suffix),
    ]
    name = " ".join(part for part in parts if part)
    return name or None


def _build_party_from_row(row: dict, *, is_secured: bool = False) -> ScrapedParty | None:
    organization_name = _clean_name_part(row.get("organizationname"))
    first_name = _clean_name_part(row.get("firstname"))
    middle_name = _clean_name_part(row.get("middlename"))
    last_name = _clean_name_part(row.get("lastname"))
    suffix = _clean_name_part(row.get("suffix"))

    if organization_name:
        name = organization_name
        name_type = "organization"
    else:
        name = _build_name_from_parts(first_name, middle_name, last_name, suffix)
        if not name:
            return None
        name_type = "individual"

    record_status_key = "recordstatus" if not is_secured else "recordstatus"
    source_id_key = "efsuniqueid" if not is_secured else "spid"
    return ScrapedParty(
        name=name,
        name_type=name_type,
        first_name=first_name if name_type == "individual" else None,
        middle_name=middle_name if name_type == "individual" else None,
        last_name=last_name if name_type == "individual" else None,
        suffix=suffix if name_type == "individual" else None,
        organization_name=organization_name if name_type == "organization" else None,
        address=ScrapedAddress(
            line1=(row.get("address1") or "").strip() or None,
            line2=(row.get("address2") or "").strip() or None,
            city=(row.get("city") or "").strip() or None,
            state=(row.get("state") or "").strip() or None,
            zip=(row.get("zipcode") or "").strip() or None,
            country=_normalize_country(row.get("country")),
        ),
        record_status=(row.get(record_status_key) or "active").lower(),
        source_id=(row.get(source_id_key) or "").strip() or None,
        is_assignor=is_secured and _is_truthy(row.get("assignor")),
    )


@register_scraper
class ColoradoScraper(SocrataScraper):
    jurisdiction = "CO"
    tier = 1
    portal_url = "https://data.colorado.gov/browse?limitTo=datasets&provenance=official&tags=ucc"
    has_collateral = True
    implementation_status = "validated"
    coverage_level = "full"
    coverage_notes = (
        "Free public four-dataset export with filings, debtors, secured parties, "
        "and collateral joined on fileid."
    )
    supports_incremental = True
    supports_individual_debtors = True
    enumeration_strategy = "dataset_join"
    validation_level = "end_to_end"
    base_url = "https://data.colorado.gov"
    dataset_ids = {
        "transactions": "wffy-3uut",
        "debtors": "8upq-58vz",
        "secured": "ap62-sav4",
        "collateral": "4am6-w6u4",
    }

    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        async for filing in self._fetch_filings():
            yield filing

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        where = f"filingdate >= '{since.isoformat()}'"
        async for filing in self._fetch_filings(txn_where=where):
            yield filing

    async def _fetch_filings(self, txn_where: str | None = None) -> AsyncIterator[ScrapedFiling]:
        """Load transactions in chunks, hydrate children by fileid, and stream filings."""
        filings: dict[str, ScrapedFiling] = {}
        total = 0

        logger.info("[CO] Loading transactions...")
        async for row in self._paginate(self.dataset_ids["transactions"], where=txn_where):
            fileid = (row.get("fileid") or "").strip()
            txn_id = (row.get("transactionid") or "").strip()
            if not fileid or not txn_id:
                continue

            raw_type = (row.get("transactiontype") or "").strip().lower()
            raw_category = (row.get("filingtype") or "").strip().lower()

            filings[fileid] = ScrapedFiling(
                jurisdiction="CO",
                filing_number=txn_id,
                filing_type=FILING_TYPE_MAP.get(raw_type, raw_type or None),
                filing_type_detail=(row.get("documenttype") or "").strip() or None,
                filing_category=CATEGORY_MAP.get(raw_category, raw_category or None),
                filing_date=_parse_date(row.get("filingdate")),
                lapse_date=_parse_date(row.get("lapsedate")),
                status=_derive_status(row),
                original_filing_number=(row.get("masterdocumentid") or "").strip() or None,
                master_document_id=(row.get("masterdocumentid") or "").strip() or None,
                source_url=f"https://data.colorado.gov/resource/wffy-3uut.json?fileid={fileid}",
                raw_data={
                    "filing": row,
                    "debtors": [],
                    "secured_parties": [],
                    "collateral": [],
                    "history": [],
                },
            )

            if len(filings) >= HYDRATION_CHUNK_SIZE:
                async for filing in self._hydrate_chunk(filings):
                    total += 1
                    yield filing
                filings.clear()

        if filings:
            async for filing in self._hydrate_chunk(filings):
                total += 1
                yield filing

        logger.info(f"[CO] Streamed {total:,} hydrated filings")

    async def _hydrate_chunk(self, filings: dict[str, ScrapedFiling]) -> AsyncIterator[ScrapedFiling]:
        fileids = list(filings.keys())
        where = _fileid_where(fileids)

        async for row in self._paginate(self.dataset_ids["debtors"], where=where, order_by="fileid, :id"):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            party = _build_party_from_row(row)
            if party is None:
                continue
            filings[fileid].debtors.append(party)
            filings[fileid].raw_data["debtors"].append(row)

        async for row in self._paginate(self.dataset_ids["secured"], where=where, order_by="fileid, :id"):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            party = _build_party_from_row(row, is_secured=True)
            if party is None:
                continue
            filings[fileid].secured_parties.append(party)
            filings[fileid].raw_data["secured_parties"].append(row)

        async for row in self._paginate(self.dataset_ids["collateral"], where=where, order_by="fileid, :id"):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            desc = (row.get("collateraldescription") or "").strip()
            if not desc:
                continue
            filings[fileid].collateral.append(ScrapedCollateral(
                description=desc,
                additional_description=(row.get("additionalcollateraldescription") or "").strip() or None,
                is_farm_product=_is_truthy(row.get("farmproductflag")),
                farm_product_all_years=_is_truthy(row.get("farmproductallyears")),
            ))
            filings[fileid].raw_data["collateral"].append(row)

        for filing in filings.values():
            yield filing
