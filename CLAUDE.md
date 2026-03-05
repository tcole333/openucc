# OpenUCC — Claude Code Instructions

## Project Overview
Open source UCC filing aggregator. Scrapes public UCC filings from US state data portals, stores in PostgreSQL, exposes REST API.

## Tech Stack
- Python 3.12+, FastAPI, SQLAlchemy (async), asyncpg, Alembic
- PostgreSQL 16+ (tsvector FTS, JSONB)
- httpx (async HTTP), typer (CLI), Socrata SODA API
- Testing: pytest + pytest-asyncio + testcontainers (real PostgreSQL, not SQLite)
- Package management: uv

## Project Structure
```
src/openucc/
  config.py              # pydantic-settings
  db/models.py           # SQLAlchemy ORM
  db/engine.py           # async engine + session
  db/migrations/         # Alembic
  api/app.py             # FastAPI factory
  api/routers/           # filings, debtors, secured_parties, search, jurisdictions, health
  api/schemas/models.py  # Pydantic response models
  scrapers/base.py       # BaseScraper abstract
  scrapers/socrata.py    # SocrataScraper base (handles SODA pagination)
  scrapers/registry.py   # Auto-discovery + get_scraper()
  scrapers/types.py      # ScrapedFiling, ScrapedParty, etc.
  scrapers/ct/            # Connecticut (flat Socrata)
  scrapers/co/            # Colorado (4-dataset join)
  scrapers/or_/           # Oregon (party_type split)
  ingest/pipeline.py     # Scrape orchestration
  ingest/loader.py       # PostgreSQL upsert
  cli/main.py            # typer CLI
```

## Key Commands
```bash
uv run openucc scrape CT          # Scrape Connecticut
uv run openucc scrape CO          # Scrape Colorado
uv run openucc serve              # Start API server
uv run openucc status             # Show jurisdiction coverage
uv run openucc migrate            # Run Alembic migrations
docker compose up -d db           # Start PostgreSQL
pytest -m "not integration"       # Unit tests only
pytest -m integration             # Integration tests (needs Docker)
```

## Adding a New Scraper
1. Create `src/openucc/scrapers/{state}/scraper.py`
2. Subclass `SocrataScraper`, `BulkDownloadScraper`, or `RestApiScraper`
3. Implement `fetch_all()` -> `AsyncIterator[ScrapedFiling]`
4. Register with `@register_scraper` decorator
5. Import in `registry.py:_discover_scrapers()`
6. Add jurisdiction seed data to migration
7. **Capture real fixtures from the live portal** (see below)
8. Add tests using those captured fixtures
9. **Validate the scraper against the live site** before considering it done

### Fixture and Validation Rules (CRITICAL)
- **NEVER guess or fabricate HTML/JSON fixtures.** Always capture real responses from the live data source.
- For REST APIs / Socrata: make real API calls with httpx/curl and save the actual JSON responses as test fixtures.
- For HTML scrapers: fetch real pages with httpx (or browser if auth required) and save the actual response HTML.
- **After writing the parser, run it against live data** — not just fixtures. Use `scripts/validate_scrapers.py` or write a quick script that fetches + parses + prints results.
- **A scraper is not done until `uv run openucc scrape XX` successfully loads data into PostgreSQL.** Passing unit tests alone is not sufficient — run the full pipeline end-to-end.
- If a data source requires credentials not yet available (e.g., API key pending), document clearly which parts are placeholders and will need validation once access is granted.
- If anti-bot measures (reCAPTCHA, WAF) block the scraper, **do not mark it as working**. Investigate alternatives or document it as blocked.

## Conventions
- All scrapers yield `ScrapedFiling` dataclasses — the loader handles DB persistence
- `9999-12-31` lapse dates = no expiration, normalize to `None`
- Name assembly: org name takes precedence; individual = first + middle + last + suffix
- `filing_type` is normalized (initial, amendment, etc.); `filing_type_detail` preserves source verbatim
- `filing_category` distinguishes UCC vs IRS liens vs hospital liens etc.
- FTS uses `'simple'` config for names (no stemming), `'english'` for collateral descriptions
- Cursor-based pagination on all list endpoints (not offset)
- Raw source data preserved in `raw_data` JSONB column for audit trail
