import logging

from openucc.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)

_registry: dict[str, type[BaseScraper]] = {}


def register_scraper(cls: type[BaseScraper]) -> type[BaseScraper]:
    """Decorator to register a scraper class."""
    _registry[cls.jurisdiction] = cls
    return cls


def get_scraper(jurisdiction: str) -> BaseScraper:
    """Get an instantiated scraper for a jurisdiction."""
    cls = _registry.get(jurisdiction.upper())
    if cls is None:
        available = ", ".join(sorted(_registry.keys()))
        raise ValueError(f"No scraper registered for '{jurisdiction}'. Available: {available}")
    return cls()


def list_scrapers() -> dict[str, type[BaseScraper]]:
    """Return all registered scrapers."""
    return dict(_registry)


def _discover_scrapers() -> None:
    """Import all scraper modules to trigger registration."""
    import openucc.scrapers.al.scraper  # noqa: F401
    import openucc.scrapers.ca.scraper  # noqa: F401
    import openucc.scrapers.co.scraper  # noqa: F401
    import openucc.scrapers.ct.scraper  # noqa: F401
    import openucc.scrapers.fl.scraper  # noqa: F401
    import openucc.scrapers.il.scraper  # noqa: F401
    import openucc.scrapers.ky.scraper  # noqa: F401
    import openucc.scrapers.ms.scraper  # noqa: F401
    import openucc.scrapers.ne.scraper  # noqa: F401
    import openucc.scrapers.nj.scraper  # noqa: F401
    import openucc.scrapers.nm.scraper  # noqa: F401
    import openucc.scrapers.ny.scraper  # noqa: F401
    import openucc.scrapers.ok.scraper  # noqa: F401
    import openucc.scrapers.or_.scraper  # noqa: F401
    import openucc.scrapers.ri.scraper  # noqa: F401
    import openucc.scrapers.sc.scraper  # noqa: F401
    import openucc.scrapers.wi.scraper  # noqa: F401


_discover_scrapers()
