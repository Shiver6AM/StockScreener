"""Integration fixtures: a real Postgres (TimescaleDB + pgvector) at TEST_DATABASE_URL.

The test database is wiped and migrated once per run. Never point this at real data.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.api.main import create_app
from stockscreener.config import get_settings
from stockscreener.db.session import get_sessionmaker, reset_engine_cache

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
            if not TEST_DB_URL:
                item.add_marker(pytest.mark.skip(reason="TEST_DATABASE_URL not set"))


def alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


async def _wipe(url: str) -> None:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        await conn.execute("DROP EXTENSION IF EXISTS timescaledb CASCADE")
        await conn.execute("DROP EXTENSION IF EXISTS vector CASCADE")
        await conn.execute("DROP SCHEMA public CASCADE")
        await conn.execute("CREATE SCHEMA public")
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def migrated_db() -> Iterator[None]:
    if not TEST_DB_URL:
        yield
        return
    assert "test" in TEST_DB_URL, "Refusing to wipe a database whose URL lacks 'test'."
    get_settings.cache_clear()
    reset_engine_cache()
    asyncio.run(_wipe(TEST_DB_URL))
    command.upgrade(alembic_config(), "head")
    yield


@pytest.fixture(autouse=True)
async def clean_tables() -> AsyncIterator[None]:
    if not TEST_DB_URL:
        yield
        return
    yield
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "TRUNCATE users, user_sessions, securities, universe_lists, universe_members, "
                "resource_samples, price_bars, fx_rates, signals, watchlists, watchlist_items, "
                "job_runs, provider_usage, fundamental_facts, earnings_events, "
                "insider_transactions, sec_filings, news_sources, news_authors, news_items, "
                "news_item_links, model_profiles, model_versions, scores, backtest_runs, "
                "social_sources, social_authors, social_posts, social_post_links, "
                "social_credibility, alert_settings, alert_rules, alert_events, paper_accounts, "
                "paper_positions, paper_orders, paper_equity, journal_entries, autopilot_log, "
                "autopilot_candidates, autopilot_settings "
                "RESTART IDENTITY CASCADE"
            )
        )
        await db.commit()


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
