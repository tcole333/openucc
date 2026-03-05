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


def _derive_status(row: dict) -> str:
    if (row.get("terminationflag") or "").strip().lower() in ("true", "1", "yes"):
        return "terminated"
    lapse = _parse_date(row.get("lapsedate"))
    if lapse and lapse < date.today():
        return "lapsed"
    return "active"


@register_scraper
class ColoradoScraper(SocrataScraper):
    jurisdiction = "CO"
    tier = 1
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
        """Load all 4 datasets, join on fileid, yield unified filings."""

        # Phase 1: Load transactions (filings) keyed by fileid
        filings: dict[str, ScrapedFiling] = {}
        fileid_to_txnid: dict[str, str] = {}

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
                raw_data=row,
            )
            fileid_to_txnid[fileid] = txn_id

        logger.info(f"[CO] Loaded {len(filings):,} transactions")

        # Phase 2: Attach debtors
        logger.info("[CO] Loading debtors...")
        debtor_count = 0
        async for row in self._paginate(self.dataset_ids["debtors"]):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            name = (row.get("organizationname") or "").strip()
            if not name:
                continue
            filings[fileid].debtors.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=ScrapedAddress(
                    line1=(row.get("address1") or "").strip() or None,
                    city=(row.get("city") or "").strip() or None,
                    state=(row.get("state") or "").strip() or None,
                    zip=(row.get("zipcode") or "").strip() or None,
                    country=(row.get("country") or "US").strip(),
                ),
                record_status=(row.get("recordstatus") or "active").lower(),
                source_id=(row.get("efsuniqueid") or "").strip() or None,
            ))
            debtor_count += 1
        logger.info(f"[CO] Attached {debtor_count:,} debtors")

        # Phase 3: Attach secured parties
        logger.info("[CO] Loading secured parties...")
        sp_count = 0
        async for row in self._paginate(self.dataset_ids["secured"]):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            name = (row.get("organizationname") or "").strip()
            if not name:
                continue
            filings[fileid].secured_parties.append(ScrapedParty(
                name=name,
                name_type="organization",
                organization_name=name,
                address=ScrapedAddress(
                    line1=(row.get("address1") or "").strip() or None,
                    line2=(row.get("address2") or "").strip() or None,
                    city=(row.get("city") or "").strip() or None,
                    state=(row.get("state") or "").strip() or None,
                    zip=(row.get("zipcode") or "").strip() or None,
                    country=(row.get("country") or "US").strip(),
                ),
                is_assignor=(row.get("assignor") or "").strip().lower() in ("true", "1", "yes"),
            ))
            sp_count += 1
        logger.info(f"[CO] Attached {sp_count:,} secured parties")

        # Phase 4: Attach collateral
        logger.info("[CO] Loading collateral...")
        col_count = 0
        async for row in self._paginate(self.dataset_ids["collateral"]):
            fileid = (row.get("fileid") or "").strip()
            if fileid not in filings:
                continue
            desc = (row.get("collateraldescription") or "").strip()
            if not desc:
                continue
            filings[fileid].collateral.append(ScrapedCollateral(
                description=desc,
                additional_description=(row.get("additionalcollateraldescription") or "").strip() or None,
                is_farm_product=(row.get("farmproductflag") or "").strip().lower() in ("true", "1", "yes"),
                farm_product_all_years=(row.get("farmproductallyears") or "").strip().lower() in ("true", "1", "yes"),
            ))
            col_count += 1
        logger.info(f"[CO] Attached {col_count:,} collateral records")

        for filing in filings.values():
            yield filing
