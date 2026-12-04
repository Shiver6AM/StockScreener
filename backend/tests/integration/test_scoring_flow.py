"""Scoring models, versions, live scores, history and the screener against a real database."""

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.db.models import PriceBar, Score, Security, Signal, Watchlist, WatchlistItem
from stockscreener.markets import last_completed_session, session_close_utc, sessions
from stockscreener.scoring.catalog import signal_catalog
from stockscreener.scoring.config import swing_default
from stockscreener.scoring.engine import ScoreResult
from stockscreener.scoring.service import score_now, score_universe
from stockscreener.technicals.settings import TechnicalSettings


async def _seed(db: AsyncSession) -> Security:
    sec = Security(symbol="AAPL", market="US", currency="USD", country="US", name="Apple Inc.")
    db.add(sec)
    await db.flush()
    now = datetime.now(UTC)
    end = last_completed_session("US", now)
    days = sessions("US", end - timedelta(days=60), end)
    bars, sigs = [], []
    for i, d in enumerate(days):
        close = session_close_utc("US", d)
        bars.append(
            {
                "security_id": sec.id,
                "date": d,
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100 + i * 0.1,
                "volume": 5_000_000,
                "source": "test",
            }
        )
        for e in signal_catalog():
            if e.kind == "continuous" and e.category != "news":
                sigs.append(
                    {
                        "security_id": sec.id,
                        "signal_type": e.signal_type,
                        "date": d,
                        "value": 0.6,
                        "score": 0.6,
                        "available_at": close,
                    }
                )
    # a future-dated row (published after now) must never be used
    sigs.append(
        {
            "security_id": sec.id,
            "signal_type": "event.death_cross",
            "date": end,
            "value": 1.0,
            "score": -1.0,
            "available_at": now + timedelta(hours=3),
        }
    )
    await db.execute(insert(PriceBar).values(bars))
    await db.execute(insert(Signal).values(sigs))
    await db.commit()
    return sec


async def _login(c: httpx.AsyncClient, db: AsyncSession, email: str) -> dict[str, str]:
    await auth.create_user(db, email=email, display_name=email, password="x" * 12)
    t = (await c.post("/auth/login", json={"email": email, "password": "x" * 12})).json()["token"]
    return {"Authorization": f"Bearer {t}"}


async def test_models_scores_versions_and_screener(db: AsyncSession) -> None:
    sec = await _seed(db)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        h = await _login(c, db, "me@example.com")
        other = await _login(c, db, "other@example.com")
        user_id = (await auth.user_for_token(db, h["Authorization"].split()[1])).id  # type: ignore[union-attr]
        wl = Watchlist(user_id=user_id, name="Main")
        db.add(wl)
        await db.flush()
        db.add(WatchlistItem(watchlist_id=wl.id, security_id=sec.id))
        await db.commit()

        models = (await c.get("/models", headers=h)).json()
        assert [m["name"] for m in models] == ["Swing (days to weeks)", "Long-term (~18 months)"]
        swing = models[0]
        assert swing["version"] == 1

        res = (await c.get("/securities/AAPL/score", headers=h)).json()
        assert res["composite"] > 58 and res["rating"] in ("Buy", "Strong Buy")
        assert res["disclaimer"].startswith("Personal research tool")
        assert "event.death_cross" not in {x["signal_type"] for x in res["contributions"]}
        total = sum(x["points"] for x in res["contributions"])
        assert abs(total - (res["composite"] - 50)) < 0.5

        # save a new version with technicals off: scores change, old version is kept
        cfg = swing["config"]
        cfg["categories"]["technical"]["weight"] = 0
        r = await c.post(
            f"/models/{swing['id']}/versions",
            headers=h,
            json={"config": cfg, "note": "no technicals"},
        )
        assert r.status_code == 201 and r.json()["version"] == 2
        res2 = (await c.get(f"/securities/AAPL/score?profile_id={swing['id']}", headers=h)).json()
        assert not any(x["category"] == "technical" for x in res2["contributions"])

        bad = dict(cfg, thresholds={"strong_buy": 10, "buy": 60, "sell": 40, "strong_sell": 30})
        assert (
            await c.post(f"/models/{swing['id']}/versions", headers=h, json={"config": bad})
        ).status_code == 422

        versions = (await c.get(f"/models/{swing['id']}/versions", headers=h)).json()
        assert [v["version"] for v in versions] == [2, 1]
        diff = (
            await c.get(f"/models/compare?a={versions[1]['id']}&b={versions[0]['id']}", headers=h)
        ).json()
        assert {"setting": "categories.technical.weight", "a": 0.55, "b": 0.0} in diff["changes"]
        rb = (
            await c.post(
                f"/models/{swing['id']}/rollback", headers=h, json={"version_id": versions[1]["id"]}
            )
        ).json()
        assert rb["version"] == 3 and rb["config"] == versions[1]["config"]

        prev = (
            await c.post(
                "/models/preview",
                headers=h,
                json={"config": cfg, "compare_profile_id": swing["id"]},
            )
        ).json()
        assert prev["rows"][0]["symbol"] == "AAPL" and prev["rows"][0]["saved_composite"]

        hist = (await c.get("/securities/AAPL/score-history?days=30", headers=h)).json()
        assert len(hist["points"]) >= 15

        new = (
            await c.post(
                "/models", headers=h, json={"name": "Mine", "copy_from_profile_id": swing["id"]}
            )
        ).json()
        assert new["version"] == 1
        assert (await c.post("/models", headers=h, json={"name": "Mine"})).status_code == 422

        # other users can't see or change my models
        assert (await c.get(f"/models/{swing['id']}/versions", headers=other)).status_code == 404
        assert (
            await c.post(f"/models/{swing['id']}/versions", headers=other, json={"config": cfg})
        ).status_code == 404

        out = await score_universe(db, [sec])
        assert out["scores_written"] >= 4  # >= 1 per active version (3 per user's profiles+)
        n = await db.scalar(select(func.count()).select_from(Score))
        assert n and n >= 4
        scr = (await c.get(f"/screener?profile_id={swing['id']}", headers=h)).json()
        assert scr["rows"] and scr["rows"][0]["symbol"] == "AAPL"
        wls = (await c.get(f"/scores/watchlist/{wl.id}", headers=h)).json()
        assert wls["rows"][0]["rating"] and wls["rows"][0]["change_1w"] is not None
        assert (await c.get(f"/scores/watchlist/{wl.id}", headers=other)).status_code == 404


async def test_live_score_ignores_rows_published_later(db: AsyncSession) -> None:
    sec = await _seed(db)
    now = datetime.now(UTC)
    before = (await score_now(db, [sec], swing_default(), now))[sec.id]
    # a bearish reading dated today but published an hour from now
    await db.execute(
        insert(Signal)
        .values(
            [
                {
                    "security_id": sec.id,
                    "signal_type": "event.breakdown_20d",
                    "date": now.date(),
                    "value": 1.0,
                    "score": -1.0,
                    "available_at": now + timedelta(hours=1),
                }
            ]
        )
        .on_conflict_do_nothing()
    )
    await db.commit()
    after = (await score_now(db, [sec], swing_default(), now))[sec.id]
    assert after.to_dict() == before.to_dict()
    later = (await score_now(db, [sec], swing_default(), now + timedelta(hours=2)))[sec.id]
    assert "event.breakdown_20d" in {c.signal_type for c in later.contributions}


async def test_live_score_recomputes_technicals_for_custom_settings(db: AsyncSession) -> None:
    """R10b: stored signals use the default indicator settings; a model with its own settings
    gets its technical signals recomputed from prices (and only from bars already closed)."""
    sec = await _seed(db)
    now = datetime.now(UTC)
    base = swing_default()
    custom = base.model_copy(update={"technicals": TechnicalSettings(rsi_period=7, roc_period=10)})

    def rsi(res: ScoreResult) -> float:
        return next(c.signal_score for c in res.contributions if c.signal_type == "momentum.rsi14")

    stored = (await score_now(db, [sec], base, now))[sec.id]
    assert rsi(stored) == 0.6  # the seeded row
    mine = (await score_now(db, [sec], custom, now))[sec.id]
    assert rsi(mine) != 0.6  # recomputed from the rising closes
    # the future-dated stored row is gone with the rest of the stored technicals
    assert "event.death_cross" not in {c.signal_type for c in mine.contributions}
    # a price bar from after `now` doesn't leak in
    await db.execute(
        insert(PriceBar)
        .values(
            [
                {
                    "security_id": sec.id,
                    "date": now.date() + timedelta(days=3),
                    "open": 1,
                    "high": 1,
                    "low": 1,
                    "close": 1,
                    "volume": 50_000_000,
                    "source": "test",
                }
            ]
        )
        .on_conflict_do_nothing()
    )
    await db.commit()
    again = (await score_now(db, [sec], custom, now))[sec.id]
    assert again.to_dict() == mine.to_dict()
