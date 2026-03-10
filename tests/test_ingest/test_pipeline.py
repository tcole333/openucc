from datetime import date
from pathlib import Path
from zipfile import ZipFile

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from openucc.db.models import Jurisdiction, ScrapeRun
from openucc.ingest import pipeline
from openucc.scrapers.base import BaseScraper
from openucc.scrapers.fl.scraper import FloridaScraper
from openucc.scrapers.types import ScrapedFiling

FL_FIXTURES = Path(__file__).parent.parent / "fixtures" / "fl"


class UnsupportedIncrementalScraper(BaseScraper):
    jurisdiction = "CT"

    async def fetch_all(self):
        if False:  # pragma: no cover - async generator contract
            yield


class PartialFailureScraper(BaseScraper):
    jurisdiction = "CT"

    async def fetch_all(self):
        yield ScrapedFiling(jurisdiction="CT", filing_number="GOOD001", filing_date=date(2024, 1, 1))
        yield ScrapedFiling(jurisdiction="CT", filing_number="BAD001", filing_date=date(2024, 1, 2))


@pytest.mark.asyncio
async def test_run_scrape_rejects_unsupported_since():
    scraper = UnsupportedIncrementalScraper()

    with pytest.raises(ValueError, match="does not support incremental updates"):
        await pipeline.run_scrape(scraper, since=date(2024, 1, 1))


@pytest.mark.integration
@pytest.mark.asyncio
async def test_run_scrape_marks_completed_with_errors(async_engine, monkeypatch):
    scraper = PartialFailureScraper()
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def fail_batch(session, batch):
        raise RuntimeError("force individual fallback")

    async def partial_upsert(session, filing):
        if filing.filing_number == "BAD001":
            raise RuntimeError("bad filing")
        return (1, True)

    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)
    monkeypatch.setattr(pipeline, "batch_upsert_filings", fail_batch)
    monkeypatch.setattr(pipeline, "upsert_filing", partial_upsert)

    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 1

    async with test_sessionmaker() as session:
        run = (
            await session.execute(select(ScrapeRun).order_by(ScrapeRun.id.desc()).limit(1))
        ).scalar_one()
        jurisdiction = (
            await session.execute(select(Jurisdiction).where(Jurisdiction.code == "CT"))
        ).scalar_one()

    assert run.status == "completed_with_errors"
    assert run.records_failed == 1
    assert jurisdiction.last_successful_scrape is None


def _zip_fixture(tmp_path: Path, fixture_name: str) -> Path:
    fixture_path = FL_FIXTURES / fixture_name
    zip_path = tmp_path / f"{fixture_path.stem}.zip"
    with ZipFile(zip_path, "w") as archive:
        archive.write(fixture_path, arcname=fixture_path.name)
    return zip_path


@pytest.mark.integration
@pytest.mark.asyncio
async def test_fl_run_scrape_loads_fixture_archives(async_engine, monkeypatch, tmp_path):
    scraper = FloridaScraper()
    test_sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "async_session", test_sessionmaker)

    archive_paths = {
        "filings": _zip_fixture(tmp_path, "sample_filings.csv"),
        "debtors": _zip_fixture(tmp_path, "sample_debtors.csv"),
        "secured_parties": _zip_fixture(tmp_path, "sample_secureds.csv"),
        "events": _zip_fixture(tmp_path, "sample_events.csv"),
    }

    async def fake_download_full_archives(dest):
        return archive_paths

    monkeypatch.setattr(scraper, "_download_full_archives", fake_download_full_archives)

    stats = await pipeline.run_scrape(scraper)

    assert stats["records_failed"] == 0
    assert stats["records_created"] == 2

    async with test_sessionmaker() as session:
        jurisdiction = (
            await session.execute(select(Jurisdiction).where(Jurisdiction.code == "FL"))
        ).scalar_one()

    assert jurisdiction.total_filings == 2
    assert jurisdiction.last_successful_scrape is not None
