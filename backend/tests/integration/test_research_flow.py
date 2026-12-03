"""Research runs against a real database: API -> job -> dataset file, report, summary,
saving the suggestion as a new model version, and deleting the run (and its file)."""

import json
from pathlib import Path

import httpx
import polars as pl
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.config import get_settings
from stockscreener.research.service import execute
from tests.integration.test_backtest_flow import _seed


async def test_research_api_job_and_downloads(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "research_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "backtest_workers", 1)

    async def queued(job: str, *args: object) -> bool:  # the worker would pick it up
        return job == "research_job"

    monkeypatch.setattr("stockscreener.api.routers.research.enqueue", queued)
    await _seed(db)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        await auth.create_user(db, email="rs@example.com", display_name="rs", password="x" * 12)
        tok = (
            await c.post("/auth/login", json={"email": "rs@example.com", "password": "x" * 12})
        ).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        opts = (await c.get("/research/options", headers=h)).json()
        assert "sp500" in opts["universes"]
        models = (await c.get("/models", headers=h)).json()
        pid = models[0]["id"]
        body = {
            "profile_id": pid,
            "spec": {"universe": "sp500", "step": 2, "design_end": 2023, "validation_end": 2024},
        }
        bad = await c.post("/research", json={**body, "spec": {"step": 99}}, headers=h)
        assert bad.status_code == 422
        r = await c.post("/research", json=body, headers=h)
        assert r.status_code == 201, r.text
        run_id = r.json()["id"]
        busy = await c.post("/research", json=body, headers=h)
        assert busy.status_code == 429  # one at a time
        await execute(db, run_id)
        got = (await c.get(f"/research/{run_id}", headers=h)).json()
        assert got["status"] == "done", got["error"]
        assert got["has_dataset"]
        data = tmp_path / f"run_{run_id}.parquet"
        df = pl.read_parquet(data)
        assert set(df["symbol"].unique()) == {"AAA", "BBB", "CCC"}  # benchmarks left out
        assert df.filter(pl.col("symbol") == "CCC")["in_universe"].to_list()[0] is False
        meta = json.loads(data.with_suffix(".json").read_text())
        assert meta["trials"] >= 1 and meta["spec"]["step"] == 2
        rep = await c.get(f"/research/{run_id}/report.md", headers=h)
        assert rep.status_code == 200 and "not investment advice" in rep.text
        summ = await c.get(f"/research/{run_id}/summary.json", headers=h)
        assert len(summ.content) < 30_000
        assert json.loads(summ.text)["horizon_sessions"] == 21
        assert "error" in got["summary"]["walk_forward"]  # 2 years: too short to walk forward
        before = (await c.get(f"/models/{pid}/versions", headers=h)).json()
        saved = await c.post(f"/research/{run_id}/save-suggestion", json={}, headers=h)
        assert saved.status_code == 201, saved.text
        after = (await c.get(f"/models/{pid}/versions", headers=h)).json()
        assert len(after) == len(before) + 1  # a new version; old ones kept
        listed = (await c.get("/research", headers=h)).json()
        assert listed[0]["id"] == run_id
        # someone else can't see it
        await auth.create_user(db, email="rs2@example.com", display_name="o", password="y" * 12)
        tok2 = (
            await c.post("/auth/login", json={"email": "rs2@example.com", "password": "y" * 12})
        ).json()["token"]
        other = await c.get(f"/research/{run_id}", headers={"Authorization": f"Bearer {tok2}"})
        assert other.status_code == 404
        d = await c.delete(f"/research/{run_id}", headers=h)
        assert d.status_code == 204
        assert not data.exists() and not data.with_suffix(".json").exists()
