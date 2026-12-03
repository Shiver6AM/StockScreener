"""Optimizer runs against a real database: API -> job -> report, summary, recommended
rules, saving the suggestion as a new model version, and deleting the run."""

import json

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.config import get_settings
from stockscreener.optimize.service import execute
from tests.integration.test_backtest_flow import _seed


async def test_optimizer_api_job_and_downloads(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "backtest_workers", 1)

    async def queued(job: str, *args: object) -> bool:  # the worker would pick it up
        return job == "optimizer_job"

    monkeypatch.setattr("stockscreener.api.routers.optimizer.enqueue", queued)
    await _seed(db)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        await auth.create_user(db, email="op@example.com", display_name="op", password="x" * 12)
        tok = (
            await c.post("/auth/login", json={"email": "op@example.com", "password": "x" * 12})
        ).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        opts = (await c.get("/optimizer/options", headers=h)).json()
        assert "sp500" in opts["universes"] and "quick" in opts["sizes"]
        assert "not investment advice" in opts["disclaimer"]
        pid = (await c.get("/models", headers=h)).json()[0]["id"]
        spec = {
            "universe": "sp500",
            "size": "quick",
            "design_end": 2023,
            "validation_end": 2024,
            "sample_step": 3,
            "random_portfolios": 3,
        }
        body = {"profile_id": pid, "spec": spec}
        bad = await c.post("/optimizer", json={**body, "spec": {"size": "huge"}}, headers=h)
        assert bad.status_code == 422
        missing = await c.post(
            "/optimizer", json={**body, "spec": {**spec, "research_run_id": 999}}, headers=h
        )
        assert missing.status_code == 422
        r = await c.post("/optimizer", json=body, headers=h)
        assert r.status_code == 201, r.text
        run_id = r.json()["id"]
        busy = await c.post("/optimizer", json=body, headers=h)
        assert busy.status_code == 429  # one at a time
        await execute(db, run_id)
        got = (await c.get(f"/optimizer/{run_id}", headers=h)).json()
        assert got["status"] == "done", got["error"]
        assert got["headline"]["checks_total"] == 8
        assert got["strategy"]["entry_ratings"] == ["Buy", "Strong Buy"]
        assert got["summary"]["trials_this_run"] >= 16
        rep = await c.get(f"/optimizer/{run_id}/report.md", headers=h)
        assert rep.status_code == 200 and "not investment advice" in rep.text
        summ = await c.get(f"/optimizer/{run_id}/summary.json", headers=h)
        assert len(summ.content) < 30_000
        assert json.loads(summ.text)["rules"]["grid_size"] == 16
        before = (await c.get(f"/models/{pid}/versions", headers=h)).json()
        saved = await c.post(f"/optimizer/{run_id}/save-suggestion", json={}, headers=h)
        assert saved.status_code == 201, saved.text
        after = (await c.get(f"/models/{pid}/versions", headers=h)).json()
        assert len(after) == len(before) + 1  # a new version; old ones kept
        listed = (await c.get("/optimizer", headers=h)).json()
        assert listed[0]["id"] == run_id
        await auth.create_user(db, email="op2@example.com", display_name="o", password="y" * 12)
        tok2 = (
            await c.post("/auth/login", json={"email": "op2@example.com", "password": "y" * 12})
        ).json()["token"]
        other = await c.get(f"/optimizer/{run_id}", headers={"Authorization": f"Bearer {tok2}"})
        assert other.status_code == 404
        d = await c.delete(f"/optimizer/{run_id}", headers=h)
        assert d.status_code == 204
