import asyncio
import logging

import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(name="openucc", help="Open source UCC filing aggregator")
console = Console()


@app.command()
def scrape(
    jurisdiction: str = typer.Argument(help="State code (e.g. CT, CO, OR)"),
    since: str | None = typer.Option(None, help="Only fetch filings since this date (YYYY-MM-DD)"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
):
    """Scrape UCC filings for a given jurisdiction."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    from datetime import date as date_type

    from openucc.scrapers.registry import get_scraper

    scraper = get_scraper(jurisdiction)
    since_date = date_type.fromisoformat(since) if since else None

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

    uvicorn.run("openucc.api.app:create_app", factory=True, host=host, port=port, reload=reload)


@app.command()
def status():
    """Show scraper status and jurisdiction coverage."""

    async def _status():
        from sqlalchemy import select

        from openucc.db.engine import async_session
        from openucc.db.models import Jurisdiction

        async with async_session() as session:
            result = await session.execute(select(Jurisdiction).order_by(Jurisdiction.tier, Jurisdiction.code))
            jurisdictions = result.scalars().all()

        table = Table(title="OpenUCC Jurisdiction Coverage")
        table.add_column("Code", style="cyan")
        table.add_column("Name")
        table.add_column("Tier", justify="right")
        table.add_column("Status")
        table.add_column("Source")
        table.add_column("Filings", justify="right")
        table.add_column("Last Scrape")
        table.add_column("Collateral")
        table.add_column("Images")

        for j in jurisdictions:
            status_style = {"active": "green", "planned": "yellow"}.get(j.scraper_status, "red")
            table.add_row(
                j.code,
                j.name,
                str(j.tier),
                f"[{status_style}]{j.scraper_status}[/{status_style}]",
                j.data_source_type or "-",
                f"{j.total_filings:,}" if j.total_filings else "-",
                j.last_successful_scrape.strftime("%Y-%m-%d %H:%M") if j.last_successful_scrape else "-",
                "Y" if j.has_collateral else "-",
                "Y" if j.has_images else "-",
            )

        console.print(table)

    asyncio.run(_status())


@app.command()
def migrate(
    revision: str = typer.Option("head", help="Target revision"),
):
    """Run database migrations."""
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, revision)
    console.print("[green]Migrations applied.[/green]")


if __name__ == "__main__":
    app()
