from datetime import UTC, datetime, timedelta

import httpx
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from typer.testing import CliRunner

from stockscreener import auth
from stockscreener.cli import app as cli_app
from stockscreener.db.models import ResourceSample
from stockscreener.resources import record_sample, utilization_summary

from .conftest import alembic_config


def test_models_match_migrations() -> None:
    command.check(alembic_config())  # raises if models and migrations differ


async def test_extensions_and_hypertable(db: AsyncSession) -> None:
    exts = set((await db.scalars(text("SELECT extname FROM pg_extension"))).all())
    assert {"timescaledb", "vector"} <= exts
    hypertables = set(
        await db.scalars(text("SELECT hypertable_name FROM timescaledb_information.hypertables"))
    )
    assert "resource_samples" in hypertables


async def test_health_reports_database(client: httpx.AsyncClient) -> None:
    r = await client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] is True
    assert body["disclaimer"]


async def test_resource_sampling_and_summary(db: AsyncSession, client: httpx.AsyncClient) -> None:
    now = datetime.now(UTC)
    for i in range(10):
        db.add(ResourceSample(ts=now - timedelta(hours=i + 1), cpu_pct=5.0, mem_pct=10.0))
    db.add(ResourceSample(ts=now - timedelta(days=8), cpu_pct=99.0, mem_pct=99.0))  # outside window
    await db.commit()
    sample = await record_sample(db)
    assert 0 <= sample.cpu_pct <= 100
    summary = await utilization_summary(db)
    assert summary.samples == 11

    await auth.create_user(db, email="a@example.com", display_name="A", password="x" * 12)
    login = await client.post("/auth/login", json={"email": "a@example.com", "password": "x" * 12})
    token = login.json()["token"]
    r = await client.get("/system/resources", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["samples"] == 11


def test_cli_create_and_list_users() -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli_app,
        ["create-user", "--email", "cli@example.com", "--name", "Cli", "--admin"],
        input="a-long-cli-password\na-long-cli-password\n",
    )
    assert result.exit_code == 0, result.output
    assert "Created admin cli@example.com" in result.output

    listed = runner.invoke(cli_app, ["list-users"])
    assert "cli@example.com" in listed.output

    check = runner.invoke(cli_app, ["db-check"])
    assert check.exit_code == 0, check.output
