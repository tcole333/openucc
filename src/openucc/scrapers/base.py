import abc
import logging
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.types import ScrapedFiling

logger = logging.getLogger(__name__)


class BaseScraper(abc.ABC):
    jurisdiction: str
    tier: int = 1
    data_source_type: str = "unknown"
    rate_limit_seconds: float = 1.0

    @abc.abstractmethod
    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Fetch all filings from this jurisdiction."""
        yield  # type: ignore[misc]

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        """Fetch filings updated since the given date. Defaults to fetch_all."""
        async for filing in self.fetch_all():
            if filing.filing_date and filing.filing_date >= since:
                yield filing

    async def health_check(self) -> bool:
        """Check if the data source is accessible."""
        return True
