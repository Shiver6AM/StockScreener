"""Autopilot end to end against a real database: switching it on creates the champion and
its paper account; a tick starts an experiment; a finished optimizer run goes through the
backtest gate into paper trading; a paper record that beats the champion and the index is
promoted as a new champion version; a failing run is rejected; summaries are queued."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.autopilot import service
from stockscreener.autopilot.service import SettingsIn
from stockscreener.db.models import (
    AlertEvent,
    AutopilotCandidate,
    AutopilotLog,
    ModelProfile,
    ModelVersion,
    OptimizerRun,
    PaperAccount,
    PaperEquity,
    PaperOrder,
    PriceBar,
    Security,
)
from stockscreener.optimize.memory import pack
from stockscreener.scoring.config import swing_default
from stockscreener.scoring.pit import TORONTO
from stockscreener.scoring.service import ensure_default_profiles

TUE = datetime(2026, 12, 8, 23, 40, tzinfo=TORONTO)


class Queue:
    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    async def __call__(self, job: str, *args: object) -> bool:
        self.jobs.append((job, *args))
        return True


def _passing_summary() -> dict[str, Any]:
    return {
        "acceptance": [{"check": f"check {i}", "passed": True, "value": 1.0} for i in range(8)],
        "checks": {
            "trials": 120,  # trading-rule trials, counted by later runs' deflated Sharpe
            "validation": {
                "max_drawdown": -15.0,
                "excess_cagr": 2.5,
                "sharpe": 1.0,
                "trades_per_year": 8.0,
            },
        },
        "spec": {"max_stocks": None},
        "trials_total": 500,
        # the deep search's memory, passed on to later runs (ADR 0022)
        "deep": {
            "memory": {
                **pack([({"split": 0.6, "technical:trend": 2.0}, 0.05, 0.045)]),
                "influence": {"split": 0.01},
            }
        },
    }


def _suggested() -> dict[str, Any]:
    cfg = swing_default()
    cfg.categories["technical"].weight = 0.8  # differs from the champion
    return cfg.model_dump(mode="json")


async def _finish(
    db: AsyncSession, run_id: int, summary: dict[str, Any], at: datetime = TUE
) -> None:
    run = await db.get(OptimizerRun, run_id)
    assert run is not None
    run.status = "done"
    run.summary = summary
    run.started_at = at - timedelta(hours=2)
    run.finished_at = at
    run.suggested_config = _suggested()
    run.strategy = {"max_positions": 8, "rebalance_every": 5, "stop_loss_pct": 12.0}
    await db.commit()


async def test_autopilot_flow(client: httpx.AsyncClient, db: AsyncSession) -> None:
    u = await auth.create_user(db, email="ap@example.com", display_name="ap", password="x" * 12)
    uid = u.id
    await ensure_default_profiles(db, uid)
    spy = Security(symbol="SPY", market="US", currency="USD", country="US", name="SPY")
    db.add(spy)
    await db.commit()
    spy_id = spy.id

    st = await service.update_settings(
        db, uid, SettingsIn(enabled=True, base_currency="USD", starting_cash=50_000), TUE
    )
    champ_profile, champ_acct = st.champion_profile_id, st.champion_account_id
    assert champ_profile and champ_acct
    prof = await db.get(ModelProfile, champ_profile)
    assert prof is not None and prof.name == "Autopilot"
    acct = await db.get(PaperAccount, champ_acct)
    assert acct is not None and acct.mode == "auto" and acct.universe == "sp500"
    v1 = await db.scalar(select(ModelVersion).where(ModelVersion.profile_id == champ_profile))
    assert v1 is not None
    # the starting model (Swing: news .30 + social .10) has its untested weight capped
    assert v1.config["categories"]["news"]["weight"] < 0.30  # type: ignore[index]

    # first night: a full deep "tweak" run starts; a daily summary is queued
    q = Queue()
    res = await service.tick(db, uid, TUE, q)
    assert res["started"] is not None and q.jobs[0][0] == "optimizer_job"
    run = await db.get(OptimizerRun, q.jobs[0][1])
    assert run is not None
    assert run.spec["deep"] is True and run.spec["size"] == "full"
    assert run.spec["validation_end"] == 2023  # the holdout years are never used
    # judged against the champion and its rules, at a low trading pace, with its own seed
    assert run.spec["champion"] is not None and run.spec["champion_strategy"] is not None
    assert run.spec["max_trades_per_year"] == 20 and run.spec["seed"] > 0
    assert res["summaries"] == ["autopilot:daily:2026-12-08"]
    # again the same night: busy, nothing new, no duplicate summary
    res2 = await service.tick(db, uid, TUE + timedelta(minutes=5), q)
    assert res2["started"] is None and res2["summaries"] == [] and len(q.jobs) == 1

    # the run passes every check: validated, then straight into a free paper slot
    wed = TUE + timedelta(days=1)
    await _finish(db, run.id, _passing_summary(), wed - timedelta(hours=1))
    res3 = await service.tick(db, uid, wed, q)
    assert res3["moved"] == {"validated": 1, "paper_started": 1}
    c1 = await db.scalar(select(AutopilotCandidate).where(AutopilotCandidate.source == "tweak"))
    assert c1 is not None and c1.status == "paper" and c1.score == 2.5
    assert c1.paper_account_id and c1.profile_id
    c1_id, c1_acct = c1.id, c1.paper_account_id
    ch_acct = await db.get(PaperAccount, c1_acct)
    assert ch_acct is not None and ch_acct.strategy is not None
    assert ch_acct.strategy["max_positions"] == 8 and ch_acct.strategy["initial_capital"] == 50_000
    # and the next source ("lessons", from the champion, ADR 0026) started
    fresh = await db.scalar(
        select(AutopilotCandidate).where(AutopilotCandidate.source == "lessons")
    )
    assert fresh is not None and fresh.status == "optimizing"
    fresh_run = await db.get(OptimizerRun, fresh.optimizer_run_id)
    assert fresh_run is not None
    assert fresh_run.spec["deep_pick"] == "lessons" and fresh_run.spec["deep"]
    # it builds on the first run: its best weightings, and its trials counted (ADR 0022)
    assert fresh_run.spec["prior_trials"] == 120
    mem = fresh_run.spec["memory"]
    assert mem["runs"] == [run.id] and mem["points"][0]["point"]["technical:trend"] == 2.0
    assert mem["influence"] == {"split": 0.01}

    # the fresh run fails its checks: rejected with the reasons
    bad = _passing_summary()
    bad["acceptance"][5]["passed"] = False
    await _finish(db, fresh_run.id, bad, wed + timedelta(hours=20))

    # 70 sessions of paper: the challenger beats the champion and the index
    d0 = date(2026, 9, 1)
    days = [d0 + timedelta(days=i) for i in range(120) if (d0 + timedelta(days=i)).weekday() < 5][
        :70
    ]
    ch, ck, ix = 50_000.0, 50_000.0, 600.0
    for i, d in enumerate(days):
        wiggle = 0.004 if i % 2 else -0.004
        db.add(PaperEquity(account_id=c1_acct, date=d, equity=ch, cash=0, invested=ch))
        db.add(PaperEquity(account_id=champ_acct, date=d, equity=ck, cash=0, invested=ck))
        db.add(
            PriceBar(
                security_id=spy_id, date=d, open=ix, high=ix, low=ix, close=ix, volume=1, source="t"
            )
        )
        ch *= 1.003 + wiggle
        ck *= 1.0003 + wiggle
        ix *= 1.0002 + wiggle
    for _ in range(6):
        db.add(
            PaperOrder(
                account_id=c1_acct,
                security_id=spy_id,
                side="sell",
                status="filled",
                source="auto",
                created_at=datetime(2026, 10, 1, tzinfo=UTC),
                realized=10.0,
            )
        )
    await db.commit()

    thu = wed + timedelta(days=1)
    res4 = await service.tick(db, uid, thu, q)
    assert res4["moved"].get("rejected") == 1 and res4["moved"].get("promoted") == 1
    db.expire_all()
    c1 = await db.get(AutopilotCandidate, c1_id)
    assert c1 is not None and c1.status == "promoted"
    assert c1.paper is not None and c1.paper["prob_vs_champion"] >= 0.9
    fresh = await db.scalar(
        select(AutopilotCandidate).where(AutopilotCandidate.source == "lessons")
    )
    assert fresh is not None and fresh.status == "rejected" and "check 5" in (fresh.reason or "")
    # the champion profile got a new version (the old one stays); its account takes the rules
    versions = (
        await db.scalars(
            select(ModelVersion.version)
            .where(ModelVersion.profile_id == champ_profile)
            .order_by(ModelVersion.version)
        )
    ).all()
    assert list(versions) == [1, 2]
    acct = await db.get(PaperAccount, champ_acct)
    assert acct is not None and acct.strategy is not None and acct.strategy["max_positions"] == 8
    ch_acct = await db.get(PaperAccount, c1_acct)
    assert ch_acct is not None and ch_acct.paused
    kinds = set(
        (await db.scalars(select(AutopilotLog.kind).where(AutopilotLog.user_id == uid))).all()
    )
    assert {"start", "champion", "launch", "validated", "paper", "promote", "rejected"} <= kinds
    n = await db.scalar(
        select(func.count()).select_from(AlertEvent).where(AlertEvent.kind == "autopilot")
    )
    assert n == 3  # one daily summary per night (and no progress problem to report)

    # the API shows the champion, why it is trusted, and the leaderboard
    t = (
        await client.post("/auth/login", json={"email": "ap@example.com", "password": "x" * 12})
    ).json()["token"]
    h = {"Authorization": f"Bearer {t}"}
    r = await client.get("/autopilot", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["champion"]["version"] == 2
    assert body["champion"]["promoted_from"]["id"] == c1_id
    assert body["champion"]["sentences"][0].startswith("Score made of")
    assert len(body["champion"]["readiness"]) == 4
    # is it working? a verdict and each finding, on the page and on its own
    assert body["progress"]["verdict"] and len(body["progress"]["findings"]) == 8
    pr = (await client.get("/autopilot/progress", headers=h)).json()
    assert {f["key"] for f in pr["findings"]} >= {"goal", "passing", "running", "sanity"}
    assert {c["status"] for c in body["candidates"]} >= {"promoted", "rejected"}
    assert body["disclaimer"].startswith("Personal research tool")
    # the review export: everything in one file, nothing secret
    r = await client.get("/autopilot/export", headers=h)
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    ex = r.json()
    assert ex["about"]["disclaimer"].startswith("Personal research tool")
    assert ex["settings"]["enabled"] is True
    assert [v["version"] for v in ex["champion"]["versions"]] == [1, 2]
    assert ex["champion"]["paper_record"]["stats"]["sessions"] > 0
    assert {c["status"] for c in ex["candidates"]} >= {"promoted", "rejected"}
    assert ex["digest"]["candidates"] == len(ex["candidates"])
    assert ex["digest"]["check_failures"]
    assert ex["optimizer_runs"] and ex["log"]
    assert "discord.com/api/webhooks" not in r.text and "password" not in r.text.lower()
    # the compact review file (ADR 0021) built from a real export: plain JSON, much smaller
    from stockscreener.autopilot.review import compact_review

    rv = json.dumps(compact_review(ex), allow_nan=False)
    assert len(rv) < len(r.text) and "discord.com/api/webhooks" not in rv
    r = await client.put(
        "/autopilot/settings", headers=h, json={"enabled": True, "start_profile_id": 99999}
    )
    assert r.status_code == 404


async def test_autopilot_skips_a_repeat(db: AsyncSession) -> None:
    """A machine-learning run with the same inputs as one that finished this week would give
    the same answer: the rotation moves on to the next source (ADR 0025)."""
    u = await auth.create_user(db, email="rep@example.com", display_name="rep", password="x" * 12)
    uid = u.id
    await ensure_default_profiles(db, uid)
    await service.update_settings(db, uid, SettingsIn(enabled=True, base_currency="USD"), TUE)
    bad = _passing_summary()
    bad["acceptance"][5]["passed"] = False
    q = Queue()
    at = TUE
    sources: list[str] = []
    for _ in range(6):  # tweak, lessons, fresh, ml, classic, tweak
        res = await service.tick(db, uid, at, q)
        c = await db.get(AutopilotCandidate, res["started"])
        assert c is not None and c.optimizer_run_id is not None
        sources.append(c.source)
        at += timedelta(hours=2, minutes=30)
        await _finish(db, c.optimizer_run_id, bad, at - timedelta(minutes=10))
    assert sources == ["tweak", "lessons", "fresh", "ml", "classic", "tweak"]

    # lessons' turn, then ml's, with the same champion and settings: each is skipped, the
    # next source starts instead (lessons have no random points either, ADR 0026)
    for src, then in (("lessons", "fresh"), ("ml", "classic")):
        if src == "ml":
            at = TUE + timedelta(days=1)  # after the evening jobs' protected window
        src_id = await db.scalar(
            select(AutopilotCandidate.id).where(AutopilotCandidate.source == src)
        )
        res = await service.tick(db, uid, at, q)
        c = await db.get(AutopilotCandidate, res["started"])
        assert c is not None and c.source == then
        msg = await db.scalar(
            select(AutopilotLog.message)
            .where(AutopilotLog.user_id == uid, AutopilotLog.kind == "launch")
            .order_by(AutopilotLog.id.desc())
            .limit(1)
        )
        assert msg is not None and f"same inputs as #{src_id}" in msg
        assert c.optimizer_run_id is not None
        at += timedelta(hours=2, minutes=30)
        await _finish(db, c.optimizer_run_id, bad, at - timedelta(minutes=10))

    # a week later the data or the code may have changed: it runs again
    later = datetime(2026, 12, 17, 0, 10, tzinfo=TORONTO)  # 8 days on, clear of the jobs
    for _ in range(4):  # tweak, lessons, fresh, then ml
        res = await service.tick(db, uid, later, q)
        c = await db.get(AutopilotCandidate, res["started"])
        assert c is not None and c.optimizer_run_id is not None
        later += timedelta(hours=2, minutes=30)
        if c.source == "ml":
            break
        await _finish(db, c.optimizer_run_id, bad, later - timedelta(minutes=10))
    assert c.source == "ml"


async def test_overlapping_ticks_judge_a_run_once(db: AsyncSession) -> None:
    """The cron's tick and one queued after a run can overlap: one at a time per user, so a
    finished run is judged (and logged) once, and only one next experiment starts."""
    import asyncio

    from stockscreener.db.session import get_sessionmaker

    u = await auth.create_user(db, email="two@example.com", display_name="two", password="x" * 12)
    uid = u.id
    await ensure_default_profiles(db, uid)
    await service.update_settings(db, uid, SettingsIn(enabled=True, base_currency="USD"), TUE)
    q = Queue()
    res = await service.tick(db, uid, TUE, q)
    c = await db.get(AutopilotCandidate, res["started"])
    assert c is not None and c.optimizer_run_id is not None
    c_id = c.id
    bad = _passing_summary()
    bad["acceptance"][5]["passed"] = False
    at = TUE + timedelta(hours=3)
    await _finish(db, c.optimizer_run_id, bad, at - timedelta(minutes=5))

    async def one() -> dict[str, Any]:
        async with get_sessionmaker()() as s:
            return await service.tick(s, uid, at, q)

    await asyncio.gather(one(), one())
    rejected = (
        await db.scalars(
            select(AutopilotLog.id).where(
                AutopilotLog.candidate_id == c_id, AutopilotLog.kind == "rejected"
            )
        )
    ).all()
    assert len(rejected) == 1
    n = await db.scalar(
        select(func.count())
        .select_from(AutopilotCandidate)
        .where(AutopilotCandidate.user_id == uid)
    )
    assert n == 2  # the first experiment and exactly one next one
