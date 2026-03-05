"""Shared stealth browser utility for scrapers requiring anti-detection.

Uses camoufox (Firefox anti-detection) to bypass reCAPTCHA v3 and similar
bot detection systems. Provides human-like interaction helpers.

Install with: uv pip install openucc[browser]
"""

import asyncio
import logging
import random
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)


def _get_camoufox():
    """Import camoufox with helpful error message."""
    try:
        from camoufox.async_api import AsyncCamoufox

        return AsyncCamoufox
    except ImportError as e:
        raise ImportError(
            "camoufox is required for browser-based scrapers. "
            "Install it with: uv pip install openucc[browser]"
        ) from e


@asynccontextmanager
async def stealth_browser(headless: bool = True):
    """Async context manager that yields a camoufox page.

    Usage:
        async with stealth_browser() as page:
            await page.goto("https://example.com")
            html = await page.content()
    """
    camoufox_cls = _get_camoufox()

    async with camoufox_cls(headless=headless) as browser:
        page = await browser.new_page()
        try:
            yield page
        finally:
            await page.close()


async def human_delay(min_ms: int = 500, max_ms: int = 2000) -> None:
    """Sleep for a random duration to simulate human behavior."""
    delay = random.randint(min_ms, max_ms) / 1000.0
    await asyncio.sleep(delay)


async def human_type(page, element_or_selector, text: str) -> None:
    """Type text into a form field with human-like keystroke timing.

    Accepts either a Playwright Locator element or a CSS selector string.
    Clears the field first, then types each character with random delay.
    """
    element = page.locator(element_or_selector) if isinstance(element_or_selector, str) else element_or_selector
    await element.click()
    await element.fill("")
    for char in text:
        await element.press(char)
        await asyncio.sleep(random.uniform(0.05, 0.15))
