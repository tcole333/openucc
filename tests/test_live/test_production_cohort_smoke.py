import os
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from openucc.db.models import Filing
from openucc.ingest import pipeline
from openucc.scrapers.co.scraper import _build_party_from_row as co_build_party
from openucc.scrapers.co.scraper import _derive_status as co_derive_status
from openucc.scrapers.co.scraper import _parse_date as co_parse_date
from openucc.scrapers.ct.scraper import _build_party as ct_build_party
from openucc.scrapers.ct.scraper import _parse_date as ct_parse_date
from openucc.scrapers.fl.scraper import FloridaScraper
from openucc.scrapers.ne.scraper import NebraskaScraper
from openucc.scrapers.nm.scraper import NewMexicoScraper
from openucc.scrapers.nm.scraper import (
    _parse_search_party as nm_parse_search_party,
)
from openucc.scrapers.or_.scraper import _parse_date as or_parse_date
from openucc.scrapers.or_.scraper import _parse_filing_number
from openucc.scrapers.registry import get_scraper
from openucc.scrapers.wi.scraper import WisconsinScraper

RUN_LIVE_SMOKE = os.getenv("OPENUCC_RUN_LIVE_SMOKE") == "1"
RUN_LIVE_E2E = os.getenv("OPENUCC_RUN_LIVE_E2E") == "1"
RUN_LIVE_FL_SAMPLE = os.getenv("OPENUCC_RUN_LIVE_FL_SAMPLE") == "1"
RUN_LIVE_WI_SAMPLE = os.getenv("OPENUCC_RUN_LIVE_WI_SAMPLE") == "1"
RUN_LIVE_NM_SAMPLE = os.getenv("OPENUCC_RUN_LIVE_NM_SAMPLE") == "1"
RUN_LIVE_FL_FULL = os.getenv("OPENUCC_RUN_LIVE_FL_FULL") == "1"
FL_LIVE_SAMPLE_SIZE = 1000
WI_LIVE_SAMPLE_SIZE = 100
NM_LIVE_SAMPLE_SIZE = 10
LIVE_E2E_WINDOW_DAYS = {
    "CT": 30,
    "CO": 2,
    "NE": 3,
    "OR": 180,
}


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_ct_live_parser_smoke():
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            "https://data.ct.gov/resource/xfev-8smz.json",
            params={"$limit": 5, "$order": ":id"},
        )
        resp.raise_for_status()
        rows = resp.json()

    assert rows
    assert any(ct_build_party(row, "debtor") or ct_build_party(row, "sec_party") for row in rows)
    assert any(ct_parse_date(row.get("dt_accept")) for row in rows)


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_co_live_parser_smoke():
    datasets = {
        "transactions": "wffy-3uut",
        "debtors": "8upq-58vz",
        "secured": "ap62-sav4",
        "collateral": "4am6-w6u4",
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        results = {}
        for dataset_id in datasets.values():
            resp = await client.get(
                f"https://data.colorado.gov/resource/{dataset_id}.json",
                params={"$limit": 1, "$order": ":id"},
            )
            resp.raise_for_status()
            results[dataset_id] = resp.json()

    txn_row = results[datasets["transactions"]][0]
    assert co_parse_date(txn_row.get("filingdate")) is not None
    assert co_derive_status(txn_row) in {"active", "terminated", "lapsed"}
    assert results[datasets["debtors"]]
    assert results[datasets["secured"]]
    assert results[datasets["collateral"]]

    async with httpx.AsyncClient(timeout=30.0) as client:
        debtor_resp = await client.get(
            "https://data.colorado.gov/resource/8upq-58vz.json",
            params={
                "$select": (
                    "fileid,lastname,firstname,middlename,suffix,"
                    "organizationname,address1,city,state,zipcode,efsuniqueid"
                ),
                "$where": "lastname is not null and organizationname is null",
                "$limit": 1,
            },
        )
        debtor_resp.raise_for_status()
        debtor_rows = debtor_resp.json()

    assert debtor_rows
    debtor = co_build_party(debtor_rows[0])
    assert debtor is not None
    assert debtor.name_type == "individual"
    assert debtor.first_name is not None
    assert debtor.last_name is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_or_live_parser_smoke():
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            "https://data.oregon.gov/resource/snfi-f79b.json",
            params={"$limit": 5, "$order": ":id"},
        )
        resp.raise_for_status()
        rows = resp.json()

    assert rows
    for row in rows:
        filing_number = row.get("file_number")
        assert filing_number
        parsed, _ = _parse_filing_number(filing_number)
        assert parsed
        assert or_parse_date(row.get("filing_date")) is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_wi_live_parser_smoke():
    scraper = WisconsinScraper()
    try:
        org_results, org_total = await scraper._search("SMI", individual=False)
        individual_results, individual_total = await scraper._search("JOHN", individual=True)
        _, numeric_total = await scraper._search("1", individual=False)
        detail = await scraper._get_detail(individual_results[0]["lien_number"])
    finally:
        await scraper.close()

    assert org_total > 0
    assert individual_total > 0
    assert numeric_total >= 0
    assert detail is not None
    assert detail["debtor_type"] == "Individual"


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_ne_live_parser_smoke():
    scraper = NebraskaScraper()
    from openucc.scrapers.tls_client import tls_session

    async with tls_session(proxy=None, timeout=60) as session:
        session.verify = False
        processed = await scraper._get_processed_through_date(session)
        results = []
        if processed is not None:
            results = await scraper._search(
                session,
                start_date=processed.isoformat(),
                end_date=processed.isoformat(),
            )
        if not results:
            results = await scraper._search(session, org_name="A")

    assert results
    assert results[0]["filing_number"]


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_nm_live_parser_smoke():
    scraper = NewMexicoScraper()
    try:
        generic = await scraper._search("S")
        individual = await scraper._search_individual("JO", "SMITH")
    finally:
        await scraper.close()

    assert generic is not None
    generic_rows = list(generic.get("rows", {}).values())
    assert generic_rows

    assert individual is not None
    individual_rows = list(individual.get("rows", {}).values())
    assert individual_rows
    individual_party = nm_parse_search_party(individual_rows[0]["DEBTOR"])
    assert individual_party is not None
    assert individual_party.name_type == "individual"


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_SMOKE, reason="set OPENUCC_RUN_LIVE_SMOKE=1 to hit live sources")
async def test_fl_live_parser_smoke():
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        search_types = await client.get("https://publicsearchapi.floridaucc.com/search-types")
        search_types.raise_for_status()
        payload = search_types.json()["payload"]
        ids = {item["id"] for item in payload}

        search = await client.get(
            "https://publicsearchapi.floridaucc.com/Search",
            params={
                "text": "CARGO WORLD LOGISTICS",
                "searchOptionType": "OrganizationDebtorName",
                "searchOptionSubOption": "FiledActualDebtorNameList",
            },
        )
        search.raise_for_status()
        search_payload = search.json()["payload"]
        debtors = search_payload["debtors"]
        assert debtors
        filing_number = debtors[0]["uccNumber"]

        detail = await client.get(
            "https://publicsearchapi.floridaucc.com/filing-details",
            params={"filingNumber": filing_number, "searchOptionType": "DocumentNumber"},
        )
        detail.raise_for_status()
        detail_payload = detail.json()["payload"]

        download_resp = await client.get(
            "https://publicsearchapi.floridaucc.com/Downloads",
            params={"downloadType": "Full", "fileType": "Filings"},
        )
        download_resp.raise_for_status()
        signed_url = download_resp.json()["payload"]
        head = await client.head(signed_url)

    assert "OrganizationDebtorName" in ids
    assert "IndividualDebtorName" in ids
    assert detail_payload["documentType"] == "UCC1"
    assert detail_payload["uccNumber"] == filing_number
    assert head.status_code in {200, 302, 403, 405}


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(not RUN_LIVE_E2E, reason="set OPENUCC_RUN_LIVE_E2E=1 to run live end-to-end ingestion")
@pytest.mark.parametrize("jurisdiction", ["CT", "CO", "NE", "OR"])
async def test_live_end_to_end_scrape(async_engine, monkeypatch, jurisdiction):
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    scraper = get_scraper(jurisdiction)
    stats = await pipeline.run_scrape(
        scraper,
        since=date.today() - timedelta(days=LIVE_E2E_WINDOW_DAYS[jurisdiction]),
    )

    assert stats["records_failed"] == 0

    async with test_sessionmaker() as session:
        result = await session.execute(
            select(Filing).where(Filing.jurisdiction == jurisdiction).limit(1)
        )
        filing = result.scalar_one_or_none()

    assert filing is not None
    assert filing.raw_data is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_LIVE_FL_FULL,
    reason="set OPENUCC_RUN_LIVE_FL_FULL=1 to run full Florida end-to-end ingestion",
)
async def test_fl_live_end_to_end_scrape(async_engine, monkeypatch):
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    scraper = get_scraper("FL")
    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 0

    async with test_sessionmaker() as session:
        result = await session.execute(
            select(Filing).where(Filing.jurisdiction == "FL").limit(1)
        )
        filing = result.scalar_one_or_none()

    assert filing is not None
    assert filing.raw_data is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_LIVE_FL_SAMPLE,
    reason="set OPENUCC_RUN_LIVE_FL_SAMPLE=1 to run Florida sample end-to-end ingestion",
)
async def test_fl_live_sample_end_to_end_scrape(async_engine, monkeypatch):
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    scraper = FloridaScraper(max_filings=FL_LIVE_SAMPLE_SIZE)
    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 0
    assert stats["records_fetched"] == FL_LIVE_SAMPLE_SIZE

    async with test_sessionmaker() as session:
        result = await session.execute(
            select(Filing).where(Filing.jurisdiction == "FL").limit(1)
        )
        filing = result.scalar_one_or_none()

    assert filing is not None
    assert filing.raw_data is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_LIVE_WI_SAMPLE,
    reason="set OPENUCC_RUN_LIVE_WI_SAMPLE=1 to run Wisconsin sample end-to-end ingestion",
)
async def test_wi_live_sample_end_to_end_scrape(async_engine, monkeypatch):
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    scraper = WisconsinScraper(max_filings=WI_LIVE_SAMPLE_SIZE)
    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 0
    assert stats["records_fetched"] == WI_LIVE_SAMPLE_SIZE

    async with test_sessionmaker() as session:
        result = await session.execute(
            select(Filing).where(Filing.jurisdiction == "WI").limit(1)
        )
        filing = result.scalar_one_or_none()

    assert filing is not None
    assert filing.raw_data is not None


@pytest.mark.live
@pytest.mark.slow
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_LIVE_NM_SAMPLE,
    reason="set OPENUCC_RUN_LIVE_NM_SAMPLE=1 to run New Mexico sample end-to-end ingestion",
)
async def test_nm_live_sample_end_to_end_scrape(async_engine, monkeypatch):
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    scraper = NewMexicoScraper(max_filings=NM_LIVE_SAMPLE_SIZE)
    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 0
    assert stats["records_fetched"] == NM_LIVE_SAMPLE_SIZE

    async with test_sessionmaker() as session:
        result = await session.execute(
            select(Filing).where(Filing.jurisdiction == "NM").limit(1)
        )
        filing = result.scalar_one_or_none()

    assert filing is not None
    assert filing.raw_data is not None
