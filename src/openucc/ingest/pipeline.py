"""Scrape -> normalize -> load orchestration pipeline."""
import logging
from datetime import date, datetime

from openucc.db.engine import async_session
from openucc.db.models import ScrapeRun
from openucc.ingest.loader import update_jurisdiction_stats, upsert_filing
from openucc.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)

BATCH_COMMIT_SIZE = 500


async def run_scrape(scraper: BaseScraper, since: date | None = None) -> dict:
    """Run a full scrape pipeline for a jurisdiction.

    Returns stats dict with records_fetched, records_created, records_updated.
    """
    jurisdiction = scraper.jurisdiction
    logger.info(f"Starting scrape for {jurisdiction}")

    async with async_session() as session:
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

    stats = {"records_fetched": 0, "records_created": 0, "records_updated": 0}

    try:
        async with async_session() as session:
            iterator = scraper.fetch_updates(since) if since else scraper.fetch_all()

            async for filing in iterator:
                stats["records_fetched"] += 1
                _, was_created = await upsert_filing(session, filing)
                if was_created:
                    stats["records_created"] += 1
                else:
                    stats["records_updated"] += 1

                if stats["records_fetched"] % BATCH_COMMIT_SIZE == 0:
                    await session.commit()
                    logger.info(
                        f"[{jurisdiction}] Progress: {stats['records_fetched']:,} fetched, "
                        f"{stats['records_created']:,} created, {stats['records_updated']:,} updated"
                    )

            await session.commit()

            # Update jurisdiction stats
            await update_jurisdiction_stats(session, jurisdiction)
            await session.commit()

        # Mark scrape run as completed
        async with async_session() as session:
            run = await session.get(ScrapeRun, run_id)
            run.status = "completed"
            run.completed_at = datetime.now()
            run.records_fetched = stats["records_fetched"]
            run.records_created = stats["records_created"]
            run.records_updated = stats["records_updated"]
            await session.commit()

        logger.info(
            f"[{jurisdiction}] Scrape completed: {stats['records_fetched']:,} fetched, "
            f"{stats['records_created']:,} created, {stats['records_updated']:,} updated"
        )

    except Exception as e:
        logger.exception(f"[{jurisdiction}] Scrape failed: {e}")
        async with async_session() as session:
            run = await session.get(ScrapeRun, run_id)
            if run:
                run.status = "failed"
                run.completed_at = datetime.now()
                run.error_message = str(e)
                await session.commit()
        raise

    finally:
        if hasattr(scraper, "close"):
            await scraper.close()

    return stats
