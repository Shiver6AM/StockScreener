"""Backtests against a real database: API -> job -> stored report, and the rebuilt history
scoring exactly like the live (stored-signal) path."""

from datetime import date

import httpx
import polars as pl
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.backtest.config import BacktestSpec
from stockscreener.backtest.service import execute, prepare_all
from stockscreener.db.models import (
    BacktestRun,
    FxRate,
    PriceBar,
    Security,
    UniverseList,
    UniverseMember,
)
from stockscreener.ingestion.signals import compute_signals
from stockscreener.markets import Market, session_close_utc
from stockscreener.scoring.config import swing_default
from stockscreener.scoring.service import score_now
from tests.backtest_helpers import walk_bars

START, END = date(2022, 1, 3), date(2024, 6, 28)


async def _seed(db: AsyncSession) -> list[Security]:
    specs = [
        ("AAA", "US", "USD", 1),
        ("BBB", "US", "USD", 2),
        ("CCC", "US", "USD", 3),
        ("DDD", "TSX", "CAD", 4),
        ("SPY", "US", "USD", 5),
        ("XIU", "TSX", "CAD", 6),
    ]
    secs = []
    for sym, market, ccy, seed in specs:
        sec = Security(
            symbol=sym,
            market=market,
            currency=ccy,
            country=market[:2],
            name=f"{sym} Corp",
            sector="Industrials",
        )
        db.add(sec)
        await db.flush()
        bars = walk_bars(Market(market), START, END, seed=seed, drift=0.0006 - 0.0002 * seed)
        await db.execute(
            insert(PriceBar).values(
                [{**r, "security_id": sec.id, "source": "test"} for r in bars.to_dicts()]
            )
        )
        secs.append(sec)
    ul = UniverseList(slug="sp500", name="S&P 500")
    db.add(ul)
    await db.flush()
    db.add_all(
        [
            UniverseMember(list_id=ul.id, security_id=secs[0].id, valid_from=date(2000, 1, 1)),
            UniverseMember(list_id=ul.id, security_id=secs[1].id, valid_from=date(2000, 1, 1)),
            UniverseMember(list_id=ul.id, security_id=secs[2].id, valid_from=date(2023, 6, 1)),
        ]
    )
    days = walk_bars(Market.TSX, START, END, seed=9).get_column("date").to_list()
    await db.execute(
        insert(FxRate).values(
            [
                {"pair": "USDCAD", "date": d, "rate": 1.3 + 0.0001 * i, "source": "test"}
                for i, d in enumerate(days)
            ]
        )
    )
    await db.commit()
    return secs


async def test_backtest_api_job_and_report(db: AsyncSession) -> None:
    secs = await _seed(db)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        await auth.create_user(db, email="bt@example.com", display_name="bt", password="x" * 12)
        tok = (
            await c.post("/auth/login", json={"email": "bt@example.com", "password": "x" * 12})
        ).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        opts = (await c.get("/backtests/options", headers=h)).json()
        pid = next(iter(opts["defaults"]))
        assert any(e["type"] == "rating:Strong Buy" for e in opts["events"])
        body = {
            "profile_id": int(pid),
            "universe": "sp500",
            "start": "2023-01-03",
            "end": "2024-06-28",
            "strategy": {**opts["defaults"][pid], "min_confidence": 0, "max_positions": 2},
        }
        r = await c.post("/backtests", json=body, headers=h)
        assert r.status_code == 201, r.text
        run_id = r.json()["id"]
        # bad requests
        bad = await c.post("/backtests", json={**body, "end": "2022-01-01"}, headers=h)
        assert bad.status_code == 422
        # the worker would pick this up; run it here (with worker processes)
        await execute(db, run_id)
        got = (await c.get(f"/backtests/{run_id}", headers=h)).json()
        assert got["status"] == "done", got["error"]
        res = got["results"]
        assert res["summary"]["trades"]["trades"] + res["summary"]["trades"]["open_at_end"] > 0
        assert res["benchmark"]["symbol"] == "SPY"
        assert res["coverage"]["securities_scored"] == 3
        trades_c = [t for t in res["trades"] if t["symbol"] == "CCC"]
        assert all(t["signal_date"] >= "2023-06-01" for t in trades_c)
        # a second run with other rules, then compare
        body2 = {
            **body,
            "strategy": {**body["strategy"], "max_positions": 1},
            "name": "One at a time",
        }
        run2 = (await c.post("/backtests", json=body2, headers=h)).json()["id"]
        await execute(db, run2)
        cmp = (await c.get(f"/backtests/compare?ids={run_id}&ids={run2}", headers=h)).json()
        assert any(d["setting"] == "strategy.max_positions" for d in cmp["differences"])
        assert cmp["runs"][0]["curve"]["equity"][0] == 100
        # time machine and event study
        tm = (
            await c.post(
                "/backtests",
                json={
                    "profile_id": int(pid),
                    "mode": "time_machine",
                    "universe": "all",
                    "start": "2023-09-01",
                    "end": "2023-09-01",
                },
                headers=h,
            )
        ).json()
        ev = await c.post(
            "/backtests",
            json={**body, "mode": "event_study", "event_types": ["rating:Strong Buy"]},
            headers=h,
        )
        assert ev.status_code == 201, ev.text
        await execute(db, ev.json()["id"])
        ev_res = (await c.get(f"/backtests/{ev.json()['id']}", headers=h)).json()
        assert ev_res["status"] == "done", ev_res["error"]
        assert ev_res["results"]["events"]["types"][0]["event_type"] == "rating:Strong Buy"
        await execute(db, tm["id"])
        tm_res = (await c.get(f"/backtests/{tm['id']}", headers=h)).json()
        assert tm_res["status"] == "done", tm_res["error"]
        assert {r["symbol"] for r in tm_res["results"]["rows"]} == {"AAA", "BBB", "CCC", "DDD.TO"}
        listed = (await c.get("/backtests", headers=h)).json()
        assert {x["id"] for x in listed} >= {run_id, run2, tm["id"]}
        assert (await c.delete(f"/backtests/{run2}", headers=h)).status_code == 204
        # other users can't see it
        await auth.create_user(db, email="o@example.com", display_name="o", password="y" * 12)
        tok2 = (
            await c.post("/auth/login", json={"email": "o@example.com", "password": "y" * 12})
        ).json()["token"]
        assert (
            await c.get(f"/backtests/{run_id}", headers={"Authorization": f"Bearer {tok2}"})
        ).status_code == 404
    assert (await db.scalar(select(BacktestRun).where(BacktestRun.id == run_id))) is not None
    del secs


async def test_rebuilt_history_scores_like_the_live_path(db: AsyncSession) -> None:
    """The backtest recomputes signals from bars; the live path reads the stored ones. For a
    day inside the stored window both must give the very same score."""
    secs = (await _seed(db))[:2]
    await compute_signals(db, list((await db.scalars(select(Security))).all()))
    cfg = swing_default()
    day = date(2024, 6, 14)
    spec = BacktestSpec(profile_id=1, start=day, end=day, mode="time_machine", universe="all")
    prepared, _, _ = await prepare_all(db, secs, spec, cfg, workers=1)
    live = await score_now(db, secs, cfg, now=session_close_utc("US", day))
    for p in prepared:
        i = p.scores.index[day]
        assert p.scores.composite[i] == live[p.ref.id].composite
        assert p.scores.ratings[i] == live[p.ref.id].rating
        assert int(p.scores.confidence[i]) == live[p.ref.id].confidence
    assert pl.Series([p.ref.symbol for p in prepared]).to_list() == ["AAA", "BBB"]
