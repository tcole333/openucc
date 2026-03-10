import logging

from sqlalchemy import insert, select, update

from openucc.db.models import Jurisdiction
from openucc.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)

_registry: dict[str, type[BaseScraper]] = {}
_jurisdiction_names = {
    "AL": "Alabama",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "FL": "Florida",
    "IL": "Illinois",
    "KY": "Kentucky",
    "MS": "Mississippi",
    "NE": "Nebraska",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "WI": "Wisconsin",
}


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


def get_scraper_capabilities(jurisdiction: str) -> dict:
    cls = _registry[jurisdiction]
    values = {
        "tier": cls.tier,
        "scraper_status": "blocked" if cls.implementation_status == "blocked" else "active",
        "data_source_type": cls.data_source_type,
        "implementation_status": cls.implementation_status,
        "coverage_level": cls.coverage_level,
        "coverage_notes": cls.coverage_notes,
        "supports_incremental": cls.supports_incremental,
        "supports_individual_debtors": cls.supports_individual_debtors,
        "enumeration_strategy": cls.enumeration_strategy,
        "validation_level": cls.validation_level,
    }
    if cls.portal_url is not None:
        values["portal_url"] = cls.portal_url
    if cls.has_collateral is not None:
        values["has_collateral"] = cls.has_collateral
    if cls.has_images is not None:
        values["has_images"] = cls.has_images
    return values


async def sync_jurisdiction_capabilities(session) -> None:
    """Sync scraper-declared capabilities into jurisdictions."""
    if not _registry:
        return

    codes = sorted(_registry.keys())
    existing_result = await session.execute(
        select(Jurisdiction.code).where(Jurisdiction.code.in_(codes))
    )
    existing_codes = set(existing_result.scalars())

    for code in codes:
        values = get_scraper_capabilities(code)
        if code in existing_codes:
            await session.execute(
                update(Jurisdiction)
                .where(Jurisdiction.code == code)
                .values(**values)
            )
            continue

        await session.execute(
            insert(Jurisdiction).values(
                code=code,
                name=_jurisdiction_names.get(code, code),
                **values,
            )
        )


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
