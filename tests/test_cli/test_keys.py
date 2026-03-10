import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from openucc.cli.main import app
from openucc.db.models import ApiKey

runner = CliRunner()


@pytest.mark.integration
def test_keys_create_list_and_revoke(async_engine, monkeypatch):
    from openucc.db import engine as db_engine

    async_url = async_engine.url.render_as_string(hide_password=False)
    cli_engine = create_async_engine(async_url, echo=False, poolclass=NullPool)
    test_sessionmaker = async_sessionmaker(cli_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_engine, "async_session", test_sessionmaker)

    try:
        created = runner.invoke(app, ["keys", "create", "integration-key", "--daily-quota", "10"])
        assert created.exit_code == 0
        assert "API key created." in created.stdout
        prefix = next(line.split(":", 1)[1].strip() for line in created.stdout.splitlines() if "Prefix:" in line)
        secret = next(line.split(":", 1)[1].strip() for line in created.stdout.splitlines() if "Secret:" in line)

        assert prefix
        assert secret.startswith("opk_live_")

        listed = runner.invoke(app, ["keys", "list"])
        assert listed.exit_code == 0

        revoked = runner.invoke(app, ["keys", "revoke", prefix])
        assert revoked.exit_code == 0
        assert prefix in revoked.stdout

        listed_again = runner.invoke(app, ["keys", "list"])
        assert listed_again.exit_code == 0
        async def _fetch_key():
            async with test_sessionmaker() as session:
                result = await session.execute(select(ApiKey).where(ApiKey.display_prefix == prefix))
                return result.scalar_one()

        api_key = asyncio.run(_fetch_key())
        assert api_key.is_active is False
    finally:
        asyncio.run(cli_engine.dispose())
