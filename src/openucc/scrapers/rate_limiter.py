import asyncio
import time
from collections import defaultdict


class RateLimiter:
    """Per-domain token bucket rate limiter."""

    def __init__(self, default_interval: float = 1.0):
        self._default_interval = default_interval
        self._domain_intervals: dict[str, float] = {}
        self._last_request: dict[str, float] = defaultdict(float)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def set_interval(self, domain: str, interval: float) -> None:
        self._domain_intervals[domain] = interval

    async def acquire(self, domain: str) -> None:
        async with self._locks[domain]:
            interval = self._domain_intervals.get(domain, self._default_interval)
            elapsed = time.monotonic() - self._last_request[domain]
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)
            self._last_request[domain] = time.monotonic()


rate_limiter = RateLimiter()
