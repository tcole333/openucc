import asyncio
from datetime import UTC, datetime, timedelta

import typer
from rich import box
from rich.console import Console
from rich.table import Table
from sqlalchemy import select

from openucc.logging import configure_logging

app = typer.Typer(name="openucc", help="Open source UCC filing aggregator")
keys_app = typer.Typer(help="Manage private API keys")
app.add_typer(keys_app, name="keys")
console = Console()

FRESHNESS_TARGET_HOURS = {
    "CT": 24,
    "CO": 24,
    "OR": 24,
    "NE": 24,
    "WI": 72,
    "NM": 24 * 7,
}


@app.command()
def scrape(
    jurisdiction: str = typer.Argument(help="State code (e.g. CT, CO, OR)"),
    since: str | None = typer.Option(None, help="Only fetch filings since this date (YYYY-MM-DD)"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
):
    """Scrape UCC filings for a given jurisdiction."""
    configure_logging(force=True, level="DEBUG" if verbose else None)

    from datetime import date as date_type

    from openucc.scrapers.registry import get_scraper

    scraper = get_scraper(jurisdiction)
    since_date = date_type.fromisoformat(since) if since else None
    if scraper.implementation_status == "blocked":
        raise typer.BadParameter(
            f"{jurisdiction.upper()} is blocked until live validation and real fixtures are available"
        )
    if since_date and not scraper.supports_incremental:
        raise typer.BadParameter(f"{jurisdiction.upper()} does not support --since incremental scraping")

    console.print(f"[bold]Scraping {jurisdiction.upper()}...[/bold]")

    from openucc.ingest.pipeline import run_scrape

    stats = asyncio.run(run_scrape(scraper, since=since_date))

    console.print("\n[green]Done![/green]")
    console.print(f"  Fetched:  {stats['records_fetched']:,}")
    console.print(f"  Created:  {stats['records_created']:,}")
    console.print(f"  Updated:  {stats['records_updated']:,}")


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0", help="Bind host"),
    port: int = typer.Option(8000, help="Bind port"),
    reload: bool = typer.Option(False, help="Enable auto-reload"),
):
    """Start the OpenUCC API server."""
    import uvicorn

    configure_logging(force=True)
    uvicorn.run("openucc.api.app:create_app", factory=True, host=host, port=port, reload=reload)


@app.command()
def status():
    """Show scraper status and jurisdiction coverage."""

    async def _status():
        from openucc.db.engine import async_session
        from openucc.db.models import Jurisdiction
        from openucc.scrapers.registry import sync_jurisdiction_capabilities

        async with async_session() as session:
            await sync_jurisdiction_capabilities(session)
            await session.commit()
            result = await session.execute(select(Jurisdiction).order_by(Jurisdiction.tier, Jurisdiction.code))
            jurisdictions = result.scalars().all()

        table = Table(title="OpenUCC Jurisdiction Coverage")
        table.add_column("Code", style="cyan")
        table.add_column("Name")
        table.add_column("Tier", justify="right")
        table.add_column("Scraper")
        table.add_column("Impl")
        table.add_column("Coverage")
        table.add_column("Validation")
        table.add_column("Source")
        table.add_column("Filings", justify="right")
        table.add_column("Last Scrape")
        table.add_column("Collateral")
        table.add_column("Images")

        for j in jurisdictions:
            status_style = {"active": "green", "planned": "yellow", "blocked": "red"}.get(j.scraper_status, "red")
            impl_style = {"validated": "green", "experimental": "yellow", "blocked": "red"}.get(
                j.implementation_status, "yellow"
            )
            table.add_row(
                j.code,
                j.name,
                str(j.tier),
                f"[{status_style}]{j.scraper_status}[/{status_style}]",
                f"[{impl_style}]{j.implementation_status}[/{impl_style}]",
                j.coverage_level or "-",
                j.validation_level or "-",
                j.data_source_type or "-",
                f"{j.total_filings:,}" if j.total_filings else "-",
                j.last_successful_scrape.strftime("%Y-%m-%d %H:%M") if j.last_successful_scrape else "-",
                "Y" if j.has_collateral else "-",
                "Y" if j.has_images else "-",
            )

        console.print(table)

    asyncio.run(_status())


@keys_app.command("create")
def keys_create(
    label: str = typer.Argument(help="Human-readable label for this key"),
    daily_quota: int | None = typer.Option(None, min=1, help="Optional daily request quota"),
):
    """Create a new private API key."""

    async def _create():
        from openucc.api_keys import create_api_key
        from openucc.db.engine import async_session

        async with async_session() as session:
            api_key, raw_key = await create_api_key(session, label=label, daily_quota=daily_quota)
            return api_key, raw_key

    api_key, raw_key = asyncio.run(_create())
    console.print("[green]API key created.[/green]")
    console.print(f"  Label:   {api_key.label}")
    console.print(f"  Prefix:  {api_key.display_prefix}")
    console.print(f"  Quota:   {api_key.daily_quota or 'unlimited'}")
    console.print(f"  Secret:  {raw_key}")


@keys_app.command("list")
def keys_list():
    """List configured private API keys."""

    async def _list():
        from openucc.api_keys import list_api_keys
        from openucc.db.engine import async_session

        async with async_session() as session:
            return await list_api_keys(session)

    keys = asyncio.run(_list())
    table = Table(title="OpenUCC API Keys", box=box.SIMPLE)
    table.add_column("Prefix", style="cyan")
    table.add_column("Label")
    table.add_column("Active")
    table.add_column("Quota", justify="right")
    table.add_column("Created")
    table.add_column("Last Used")
    table.add_column("Revoked")

    for api_key in keys:
        table.add_row(
            api_key.display_prefix,
            api_key.label,
            "yes" if api_key.is_active else "no",
            str(api_key.daily_quota or "-"),
            api_key.created_at.strftime("%Y-%m-%d %H:%M") if api_key.created_at else "-",
            api_key.last_used_at.strftime("%Y-%m-%d %H:%M") if api_key.last_used_at else "-",
            api_key.revoked_at.strftime("%Y-%m-%d %H:%M") if api_key.revoked_at else "-",
        )

    console.print(table)


@keys_app.command("revoke")
def keys_revoke(
    display_prefix: str = typer.Argument(help="Display prefix shown in `openucc keys list`"),
):
    """Revoke an existing private API key."""

    async def _revoke():
        from openucc.api_keys import revoke_api_key
        from openucc.db.engine import async_session

        async with async_session() as session:
            return await revoke_api_key(session, display_prefix)

    revoked = asyncio.run(_revoke())
    if revoked is None:
        raise typer.BadParameter(f"API key not found for prefix {display_prefix}")

    console.print(f"[yellow]Revoked[/yellow] {revoked.display_prefix}")


@app.command("monitor")
def monitor():
    """Check scrape freshness and recent scrape failures for the production cohort."""

    async def _monitor():
        from openucc.db.engine import async_session
        from openucc.db.models import Jurisdiction, ScrapeRun

        now = datetime.now(UTC)
        issues: list[str] = []

        async with async_session() as session:
            result = await session.execute(
                select(Jurisdiction).where(Jurisdiction.code.in_(FRESHNESS_TARGET_HOURS)).order_by(Jurisdiction.code)
            )
            jurisdictions = result.scalars().all()

            latest_runs_result = await session.execute(
                select(ScrapeRun).order_by(ScrapeRun.started_at.desc(), ScrapeRun.id.desc())
            )
            latest_runs: dict[str, ScrapeRun] = {}
            for run in latest_runs_result.scalars():
                latest_runs.setdefault(run.jurisdiction, run)

        table = Table(title="OpenUCC Freshness Monitor", box=box.SIMPLE)
        table.add_column("Code", style="cyan")
        table.add_column("Target")
        table.add_column("Last Success")
        table.add_column("Latest Run")
        table.add_column("Status")

        for jurisdiction in jurisdictions:
            target_hours = FRESHNESS_TARGET_HOURS[jurisdiction.code]
            stale_after = now - timedelta(hours=target_hours * 2)
            latest_run = latest_runs.get(jurisdiction.code)
            last_success = jurisdiction.last_successful_scrape
            status = "ok"

            if last_success is None or last_success < stale_after:
                status = "stale"
                issues.append(f"{jurisdiction.code} is stale")
            elif latest_run and latest_run.status in {"failed", "completed_with_errors"}:
                status = latest_run.status
                issues.append(f"{jurisdiction.code} latest run is {latest_run.status}")

            table.add_row(
                jurisdiction.code,
                f"{target_hours}h",
                last_success.strftime("%Y-%m-%d %H:%M") if last_success else "-",
                latest_run.started_at.strftime("%Y-%m-%d %H:%M") if latest_run and latest_run.started_at else "-",
                status,
            )

        return table, issues

    table, issues = asyncio.run(_monitor())
    console.print(table)
    if issues:
        raise typer.Exit(code=1)


@app.command()
def migrate(
    revision: str = typer.Option("head", help="Target revision"),
):
    """Run database migrations."""
    configure_logging(force=True)
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, revision)
    console.print("[green]Migrations applied.[/green]")


if __name__ == "__main__":
    app()
