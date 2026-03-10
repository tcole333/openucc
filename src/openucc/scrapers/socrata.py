import logging
from collections.abc import AsyncIterator

import httpx

from openucc.config import settings
from openucc.scrapers.base import BaseScraper
from openucc.scrapers.rate_limiter import rate_limiter

logger = logging.getLogger(__name__)


class SocrataScraper(BaseScraper):
    """Base scraper for Socrata SODA API datasets."""

    data_source_type = "socrata"
    enumeration_strategy = "bulk"
    base_url: str  # e.g. "https://data.ct.gov"
    dataset_ids: dict[str, str]  # logical_name -> dataset_id
    rate_limit_seconds: float = 0.5

    def __init__(self):
        self._client: httpx.AsyncClient | None = None
        rate_limiter.set_interval(self.base_url, self.rate_limit_seconds)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=60.0)
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _paginate(
        self,
        dataset_id: str,
        where: str | None = None,
        *,
        order_by: str = ":id",
    ) -> AsyncIterator[dict]:
        """Paginate through a Socrata dataset, yielding raw rows."""
        client = await self._get_client()
        offset = 0
        limit = settings.scraper_batch_size
        total = 0

        while True:
            params: dict[str, str | int] = {"$limit": limit, "$offset": offset, "$order": order_by}
            if settings.socrata_app_token:
                params["$$app_token"] = settings.socrata_app_token
            if where:
                params["$where"] = where

            await rate_limiter.acquire(self.base_url)
            url = f"{self.base_url}/resource/{dataset_id}.json"
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            rows = resp.json()

            if not rows:
                break

            for row in rows:
                yield row
                total += 1

            if total % 50_000 == 0:
                logger.info(f"[{self.jurisdiction}] Fetched {total:,} rows from {dataset_id}")

            if len(rows) < limit:
                break
            offset += len(rows)

        logger.info(f"[{self.jurisdiction}] Completed {dataset_id}: {total:,} total rows")

    async def health_check(self) -> bool:
        try:
            client = await self._get_client()
            for dataset_id in self.dataset_ids.values():
                url = f"{self.base_url}/resource/{dataset_id}.json"
                resp = await client.get(url, params={"$limit": 1})
                if resp.status_code != 200:
                    return False
            return True
        except Exception:
            return False
