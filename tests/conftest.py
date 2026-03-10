from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from testcontainers.postgres import PostgresContainer

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer, None, None]:
    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as container:
        yield container


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def async_engine(postgres_container: PostgresContainer) -> AsyncGenerator[AsyncEngine, None]:
    async_url = postgres_container.get_connection_url()
    sync_url = async_url.replace("+asyncpg", "")
    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", sync_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_async_engine(async_url, echo=False, pool_pre_ping=True)

    yield engine

    await engine.dispose()


@pytest_asyncio.fixture(scope="function", loop_scope="session")
async def session(async_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Per-test session with SAVEPOINT isolation.

    An outer transaction wraps the entire test. The session operates inside
    SAVEPOINTs so session.commit() works without touching the outer transaction.
    At teardown we rollback the outer transaction, giving each test a clean slate.
    """
    async with async_engine.connect() as conn:
        await conn.begin()

        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )

        try:
            yield session
        finally:
            await session.close()
            await conn.rollback()
