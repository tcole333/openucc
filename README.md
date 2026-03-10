# OpenUCC

Open source UCC filing aggregator.

## Installation

```bash
uv pip install -e .           # Core dependencies
uv pip install -e ".[dev]"    # + Development/test dependencies
```

## Optional Dependencies

| Extra | Package | Used By |
|-------|---------|---------|
| `sftp` | paramiko | Legacy/reference SFTP parsers (not required for active CO/FL scrapers) |

## Current CO/FL Sources

- `CO` uses Colorado's free public four-dataset UCC export on `data.colorado.gov`.
  The active scraper joins filings, debtors, secured parties, and collateral on `fileid`
  and now preserves both organization and individual party rows.
- `FL` uses the production Florida Secured Transaction Registry public source at
  `floridaucc.com` / `publicsearchapi.floridaucc.com`.
  The active scraper ingests full bulk downloads for `Filings`, `Debtors`,
  `Secureds`, and `Events`.

## Coverage Notes

- `CT`, `CO`, `OR`, and `WI` are currently `validated/full`.
- `NE` is `validated/partial`. The public API supports deterministic date-range
  enumeration, but the person-name search surface is not working well enough to
  prove exhaustive individual-debtor coverage.
- `NM` is `validated/partial`. The public search surface returns mixed debtor types,
  including some individuals, but the dedicated person-name API is not prefix-enumerable
  enough to prove exhaustive individual coverage.
- `FL` is still `experimental/partial` until a clean live full-bulk ingest completes.
  After that validation gate, it should remain `partial` because structured collateral
  text is not exposed in the public bulk/API surface. Public images exist, but this
  project does not OCR them.
- `FL` does not advertise incremental support until the production `Regular` download
  contract is verified.

## Production

- Production deployment is a single-VM Docker Compose setup with Caddy, PostgreSQL,
  GHCR image deploys, host-level `systemd` timers, nightly backups, and monthly restore drills.
- Hetzner provisioning is repo-managed through [provision_hetzner.sh](/Users/travcole/projects/openucc/scripts/provision_hetzner.sh),
  [cloud-init.prod.yaml](/Users/travcole/projects/openucc/deploy/cloud-init.prod.yaml), and
  [configure_cloudflare_dns.sh](/Users/travcole/projects/openucc/scripts/configure_cloudflare_dns.sh).
- Private API access is enforced with `X-API-Key` on all `/api/v1/*` routes except health.
- The production runbook is in [docs/production.md](/Users/travcole/projects/openucc/docs/production.md).

## Live Validation

Run live parser smoke tests for the current validated cohort:

```bash
OPENUCC_RUN_LIVE_SMOKE=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py
```

Run live incremental end-to-end ingestion for `CT`, `CO`, `NE`, and `OR`:

```bash
OPENUCC_RUN_LIVE_E2E=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py -k live_end_to_end_scrape
```

Run bounded live sample ingests for non-incremental or WAF-limited states:

```bash
OPENUCC_RUN_LIVE_WI_SAMPLE=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py -k wi_live_sample_end_to_end_scrape
OPENUCC_RUN_LIVE_NM_SAMPLE=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py -k nm_live_sample_end_to_end_scrape
```

Run the full Florida live ingest check against a clean PostgreSQL database:

```bash
OPENUCC_RUN_LIVE_FL_FULL=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py -k fl_live_end_to_end_scrape
```

Run a bounded Florida live sample ingest against production bulk data:

```bash
OPENUCC_RUN_LIVE_FL_SAMPLE=1 uv run pytest -q tests/test_live/test_production_cohort_smoke.py -k fl_live_sample_end_to_end_scrape
```

The Florida full ingest test downloads the production bulk archives and is intentionally
separate from the smaller smoke checks. As of March 5, 2026, the live `Filings` full ZIP
contained about `5.56M` rows, so the sample ingest is the routine validation path and the
full ingest should be treated as an operational backfill check on a clean database.
