"""Scrape -> normalize -> load orchestration pipeline."""
import logging
from datetime import UTC, date, datetime

from openucc.db.engine import async_session
from openucc.db.models import ScrapeRun
from openucc.ingest.loader import batch_upsert_filings, update_jurisdiction_stats, upsert_filing
from openucc.scrapers.base import BaseScraper
from openucc.scrapers.registry import sync_jurisdiction_capabilities
from openucc.scrapers.types import ScrapedFiling

logger = logging.getLogger(__name__)

BATCH_COMMIT_SIZE = 500


async def _flush_batch(
    session, batch: list[ScrapedFiling], stats: dict
) -> None:
    """Flush a batch of filings. On batch failure, fall back to individual upserts."""
    try:
        results = await batch_upsert_filings(session, batch)
        for _, was_created in results:
            if was_created:
                stats["records_created"] += 1
            else:
                stats["records_updated"] += 1
        await session.commit()
    except Exception:
        logger.warning(
            f"Batch upsert failed for {len(batch)} filings, falling back to individual inserts",
            exc_info=True,
        )
        await session.rollback()

        for filing in batch:
            try:
                _, was_created = await upsert_filing(session, filing)
                if was_created:
                    stats["records_created"] += 1
                else:
                    stats["records_updated"] += 1
                await session.commit()
            except Exception:
                logger.error(
                    f"Failed to upsert filing "
                    f"{filing.jurisdiction}/{filing.filing_number}: ",
                    exc_info=True,
                )
                stats["records_failed"] += 1
                await session.rollback()


async def run_scrape(scraper: BaseScraper, since: date | None = None) -> dict:
    """Run a full scrape pipeline for a jurisdiction.

    Returns stats dict with records_fetched, records_created, records_updated, records_failed.
    """
    jurisdiction = scraper.jurisdiction
    if scraper.implementation_status == "blocked":
        raise ValueError(f"{jurisdiction} is blocked and cannot be scraped until validated")
    if since and not scraper.supports_incremental:
        raise ValueError(f"{jurisdiction} does not support incremental updates")
    logger.info(f"Starting scrape for {jurisdiction}")

    async with async_session() as session:
        await sync_jurisdiction_capabilities(session)
        await session.commit()
        # Create scrape run record
        run = ScrapeRun(
            jurisdiction=jurisdiction,
            status="running",
            config={"since": since.isoformat() if since else None},
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)
        run_id = run.id

    stats = {
        "records_fetched": 0,
        "records_created": 0,
        "records_updated": 0,
        "records_failed": 0,
    }
    batch_commit_size = max(getattr(scraper, "batch_commit_size", BATCH_COMMIT_SIZE), 1)

    try:
        async with async_session() as session:
            iterator = scraper.fetch_updates(since) if since else scraper.fetch_all()
            batch: list[ScrapedFiling] = []

            async for filing in iterator:
                stats["records_fetched"] += 1
                batch.append(filing)

                if len(batch) >= batch_commit_size:
                    await _flush_batch(session, batch, stats)
                    batch.clear()
                    logger.info(
                        f"[{jurisdiction}] Progress: {stats['records_fetched']:,} fetched, "
                        f"{stats['records_created']:,} created, {stats['records_updated']:,} updated"
                        + (f", {stats['records_failed']:,} failed" if stats["records_failed"] else "")
                    )

            # Flush remaining
            if batch:
                await _flush_batch(session, batch, stats)

            run_status = "completed_with_errors" if stats["records_failed"] else "completed"
            if run_status == "completed":
                await update_jurisdiction_stats(session, jurisdiction)
                await session.commit()

        # Mark scrape run as completed
        async with async_session() as session:
            run = await session.get(ScrapeRun, run_id)
            run.status = run_status
            run.completed_at = datetime.now(UTC)
            run.records_fetched = stats["records_fetched"]
            run.records_created = stats["records_created"]
            run.records_updated = stats["records_updated"]
            run.records_failed = stats["records_failed"]
            await session.commit()

        logger.info(
            f"[{jurisdiction}] Scrape {run_status}: {stats['records_fetched']:,} fetched, "
            f"{stats['records_created']:,} created, {stats['records_updated']:,} updated"
            + (f", {stats['records_failed']:,} failed" if stats["records_failed"] else "")
        )

    except Exception as e:
        logger.exception(f"[{jurisdiction}] Scrape failed: {e}")
        async with async_session() as session:
            run = await session.get(ScrapeRun, run_id)
            if run:
                run.status = "failed"
                run.completed_at = datetime.now(UTC)
                run.error_message = str(e)
                await session.commit()
        raise

    finally:
        if hasattr(scraper, "close"):
            await scraper.close()

    return stats
