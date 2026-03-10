import abc
import logging
from collections.abc import AsyncIterator
from datetime import date

from openucc.scrapers.types import ScrapedFiling

logger = logging.getLogger(__name__)


class BaseScraper(abc.ABC):
    jurisdiction: str
    tier: int = 1
    batch_commit_size: int = 500
    data_source_type: str = "unknown"
    portal_url: str | None = None
    has_collateral: bool | None = None
    has_images: bool | None = None
    rate_limit_seconds: float = 1.0
    implementation_status: str = "experimental"
    coverage_level: str = "partial"
    coverage_notes: str | None = None
    supports_incremental: bool = False
    supports_individual_debtors: bool = False
    enumeration_strategy: str = "prefix"
    validation_level: str = "fixtures"

    @abc.abstractmethod
    async def fetch_all(self) -> AsyncIterator[ScrapedFiling]:
        """Fetch all filings from this jurisdiction."""
        yield  # type: ignore[misc]

    async def fetch_updates(self, since: date) -> AsyncIterator[ScrapedFiling]:
        """Fetch filings updated since the given date."""
        raise NotImplementedError(f"{self.jurisdiction} does not support incremental updates")

    async def health_check(self) -> bool:
        """Check if the data source is accessible."""
        return True
