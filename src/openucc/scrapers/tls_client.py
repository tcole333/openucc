"""TLS-fingerprinted HTTP client for WAF-protected state portals.

Uses curl_cffi to impersonate real browser TLS fingerprints, bypassing
WAFs that reject Python's default TLS stack (httpx, requests, aiohttp).

Install with: uv pip install openucc[tls]
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from openucc.scrapers.rate_limiter import rate_limiter

logger = logging.getLogger(__name__)

DEFAULT_IMPERSONATE = "chrome131"
MAX_RETRIES = 3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _get_curl_cffi():
    try:
        from curl_cffi.requests import AsyncSession

        return AsyncSession
    except ImportError as e:
        raise ImportError(
            "curl_cffi is required for TLS-fingerprinted scrapers. "
            "Install it with: uv pip install openucc[tls]"
        ) from e


@asynccontextmanager
async def tls_session(
    impersonate: str = DEFAULT_IMPERSONATE,
    headers: dict | None = None,
    proxy: str | None = None,
    timeout: int = 30,
) -> AsyncIterator:
    """Async context manager yielding a curl_cffi session with browser TLS fingerprint.

    Usage:
        async with tls_session() as session:
            resp = await session.get("https://example.com")
    """
    async_session_cls = _get_curl_cffi()
    merged_headers = {**HEADERS, **(headers or {})}

    session = async_session_cls(
        impersonate=impersonate,
        headers=merged_headers,
        proxy=proxy,
        timeout=timeout,
        verify=True,
    )
    try:
        yield session
    finally:
        await session.close()


async def tls_request(
    session,
    method: str,
    url: str,
    *,
    domain: str,
    rate_limit: bool = True,
    **kwargs,
) -> object:
    """Make a TLS-fingerprinted request with rate limiting and retry on 429/503.

    Returns the response object. Raises on non-retryable errors.
    """
    for retry in range(MAX_RETRIES + 1):
        if rate_limit:
            await rate_limiter.acquire(domain)
        try:
            resp = await session.request(method, url, **kwargs)
            if resp.status_code in (429, 503) and retry < MAX_RETRIES:
                wait = (2**retry) * 5
                logger.warning(
                    "TLS HTTP %d for %s, waiting %ds (retry %d/%d)",
                    resp.status_code, url, wait, retry + 1, MAX_RETRIES,
                )
                await asyncio.sleep(wait)
                continue
            return resp
        except Exception:
            if retry < MAX_RETRIES:
                wait = (2**retry) * 2
                logger.warning(
                    "TLS request error for %s, waiting %ds (retry %d/%d)",
                    url, wait, retry + 1, MAX_RETRIES,
                )
                await asyncio.sleep(wait)
                continue
            raise

    return None  # unreachable, but satisfies type checker
