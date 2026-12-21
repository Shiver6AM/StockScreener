"""Autopilot in the database (ADR 0016): settings, the champion, challengers moving through
the gates, new experiments on a schedule, and the Discord summaries."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.alerts.delivery import zone
from stockscreener.alerts.rules import Candidate
from stockscreener.alerts.service import get_settings_row, store_candidates
from stockscreener.autopilot import explain
from stockscreener.autopilot import progress as prog
from stockscreener.autopilot.gates import (
    CHAMPION_MARGIN,
    DRAWDOWN_MARGIN,
    MAX_DRAWDOWN_PCT,
    MAX_PAPER_SESSIONS,
    MAX_TRADES_PER_YEAR,
    MIN_PAPER_SESSIONS,
    MIN_PAPER_TRADES,
    PROMOTE_VS_CHAMPION,
    PROMOTE_VS_INDEX,
    UNTESTED_CAP,
    cap_untested,
    max_drawdown_pct,
    paper_verdict,
    prob_better,
    readiness,
    returns,
    untested_share,
    validation_gate,
)
from stockscreener.autopilot.plan import (
    MAX_RUNS_PER_DAY,
    REPEAT_AFTER,
    SOURCE_LABELS,
    SOURCES,
    Experiment,
    Finished,
    classic_pick,
    expected_minutes,
    fits,
    inputs_key,
    next_experiment,
    repeat_of,
)
from stockscreener.autopilot.summary import Standing, SummaryData, build
from stockscreener.backtest.config import StrategyConfig, default_strategy
from stockscreener.db.models import (
    AutopilotCandidate,
    AutopilotLog,
    AutopilotSettings,
    ModelProfile,
    OptimizerRun,
    PaperAccount,
    PaperOrder,
    PaperPosition,
    ResearchRun,
)
from stockscreener.db.session import get_engine
from stockscreener.markets import MARKETS, Market, display_symbol, parse_symbol
from stockscreener.optimize import memory as search_memory
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.paper import service as paper
from stockscreener.research.config import ResearchSpec, all_on
from stockscreener.scoring import service as scoring
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.pit import TORONTO

log = logging.getLogger(__name__)

Enqueue = Callable[..., Awaitable[bool]]
ACTIVE = ("researching", "optimizing", "validated", "paper")
UNIVERSES = {"sp500": "S&P 500", "tsx60": "S&P/TSX 60", "tsxcomp": "S&P/TSX Composite"}
STATUS_WORDS = {
    "researching": "research run",
    "optimizing": "optimizer run",
    "validated": "passed backtest checks, waiting for a paper slot",
    "paper": "paper trading",
    "promoted": "promoted",
    "rejected": "rejected",
    "retired": "retired",
}


class AutopilotError(ValueError):
    pass


class SettingsIn(BaseModel):
    enabled: bool = False
    universe: Literal["sp500", "tsx60", "tsxcomp"] = "sp500"
    base_currency: Literal["CAD", "USD"] = "CAD"
    starting_cash: float = Field(default=50_000.0, gt=0, le=1e9)
    commission: float = Field(default=0.0, ge=0, le=100)
    slippage_bps: float = Field(default=10.0, ge=0, le=500)
    fx_fee_pct: float = Field(default=1.5, ge=0, le=5)
    max_paper: int = Field(default=3, ge=1, le=5)
    start_profile_id: int | None = None


# ---------------------------------------------------------------- settings and champion


async def get_settings(db: AsyncSession, user_id: int) -> AutopilotSettings:
    st = await db.get(AutopilotSettings, user_id)
    if st is None:
        st = AutopilotSettings(
            user_id=user_id,
            enabled=False,
            universe="sp500",
            base_currency="CAD",
            starting_cash=50_000.0,
            commission=0.0,
            slippage_bps=10.0,
            fx_fee_pct=1.5,
            max_paper=3,
        )
        db.add(st)
        await db.commit()
    return st


def settings_out(st: AutopilotSettings) -> dict[str, Any]:
    return {
        "enabled": st.enabled,
        "universe": st.universe,
        "base_currency": st.base_currency,
        "starting_cash": st.starting_cash,
        "commission": st.commission,
        "slippage_bps": st.slippage_bps,
        "fx_fee_pct": st.fx_fee_pct,
        "max_paper": st.max_paper,
        "start_profile_id": st.start_profile_id,
        "champion_profile_id": st.champion_profile_id,
        "champion_account_id": st.champion_account_id,
        "enabled_at": st.enabled_at.isoformat() if st.enabled_at else None,
        "last_tick_at": st.last_tick_at.isoformat() if st.last_tick_at else None,
        "last_error": st.last_error,
    }


async def note(
    db: AsyncSession,
    user_id: int,
    kind: str,
    message: str,
    candidate_id: int | None = None,
    at: datetime | None = None,
) -> None:
    db.add(
        AutopilotLog(
            user_id=user_id,
            kind=kind,
            message=message,
            candidate_id=candidate_id,
            at=at or datetime.now(UTC),
        )
    )


async def update_settings(
    db: AsyncSession, user_id: int, body: SettingsIn, now: datetime | None = None
) -> AutopilotSettings:
    now = now or datetime.now(UTC)
    st = await get_settings(db, user_id)
    if body.start_profile_id is not None:
        p = await db.get(ModelProfile, body.start_profile_id)
        if p is None or p.user_id != user_id:
            raise AutopilotError("Model not found.")
    was_on = st.enabled
    for k in (
        "universe",
        "base_currency",
        "starting_cash",
        "commission",
        "slippage_bps",
        "fx_fee_pct",
        "max_paper",
        "start_profile_id",
    ):
        setattr(st, k, getattr(body, k))
    st.enabled = body.enabled
    if body.enabled and not was_on:
        st.enabled_at = st.enabled_at or now
        await ensure_champion(db, st, now)
        await note(db, user_id, "start", "Autopilot switched on.", at=now)
    elif was_on and not body.enabled:
        await note(
            db, user_id, "pause", "Autopilot paused: no new experiments or promotions.", at=now
        )
    await db.commit()
    return st


async def _free_name(
    db: AsyncSession, model: type[ModelProfile] | type[PaperAccount], user_id: int, name: str
) -> str:
    n, out = 1, name
    while await db.scalar(select(model.id).where(model.user_id == user_id, model.name == out)):
        n += 1
        out = f"{name} {n}"
    return out


# The owner plans to trade in a TFSA: US dividends lose 15% to withholding tax there (A2)
TFSA_WITHHOLDING_PCT = 15.0
# The champion's starting rules use the bad-market rule (approved 2026-12-05); challengers
# keep it only if the optimizer finds it helps on the design years
START_MARKET_FILTER_DAYS = 200


def _strategy(st: AutopilotSettings, base: StrategyConfig) -> StrategyConfig:
    """The challenger's or champion's rules with the owner's cash, costs and TFSA tax."""
    return base.model_copy(
        update={
            "initial_capital": st.starting_cash,
            "commission": st.commission,
            "slippage_bps": st.slippage_bps,
            "fx_fee_pct": st.fx_fee_pct,
            "us_dividend_withholding_pct": TFSA_WITHHOLDING_PCT,
        }
    )


def starting_rules(horizon: str) -> StrategyConfig:
    return default_strategy(horizon).model_copy(
        update={"market_filter_days": START_MARKET_FILTER_DAYS, "market_filter_sell_pct": 50.0}
    )


async def _account(
    db: AsyncSession,
    st: AutopilotSettings,
    name: str,
    profile_id: int,
    strategy: StrategyConfig,
    now: datetime,
) -> PaperAccount:
    return await paper.create_account(
        db,
        st.user_id,
        paper.AccountSettings(
            name=await _free_name(db, PaperAccount, st.user_id, name),
            base_currency=st.base_currency,
            starting_cash=st.starting_cash,
            mode="auto",
            profile_id=profile_id,
            strategy=_strategy(st, strategy),
            universe=st.universe,
            commission=st.commission,
            slippage_bps=st.slippage_bps,
            fx_fee_pct=st.fx_fee_pct,
        ),
        now,
    )


async def ensure_champion(db: AsyncSession, st: AutopilotSettings, now: datetime) -> None:
    """The champion profile ("Autopilot") starts as a copy of the chosen model, with news
    and social capped; a paper account trades it."""
    prof = await db.get(ModelProfile, st.champion_profile_id) if st.champion_profile_id else None
    if prof is None or prof.archived:
        start = await scoring.resolve_profile(db, st.user_id, st.start_profile_id)
        cfg, capped = cap_untested(start.config)
        name = await _free_name(db, ModelProfile, st.user_id, "Autopilot")
        pw = await scoring.create_profile(
            db, st.user_id, name, cfg, note=f"Autopilot champion, from {start.profile.name}"
        )
        st.champion_profile_id = pw.profile.id
        msg = f"Champion model {name!r} created from {start.profile.name!r}."
        if capped:
            msg += f" News and social capped at {UNTESTED_CAP:.0%} (no history to test them)."
        await note(db, st.user_id, "champion", msg, at=now)
    acct = await db.get(PaperAccount, st.champion_account_id) if st.champion_account_id else None
    if acct is None:
        pw = await scoring.get_profile(db, st.user_id, st.champion_profile_id or 0)
        acct = await _account(
            db, st, "Autopilot champion", pw.profile.id, starting_rules(pw.config.horizon), now
        )
        st.champion_account_id = acct.id
        await note(
            db, st.user_id, "champion", f"Paper account {acct.name!r} trades the champion.", at=now
        )
    await db.commit()


# ---------------------------------------------------------------- moving through the gates


async def _active(db: AsyncSession, user_id: int) -> list[AutopilotCandidate]:
    return list(
        (
            await db.scalars(
                select(AutopilotCandidate)
                .where(AutopilotCandidate.user_id == user_id, AutopilotCandidate.status.in_(ACTIVE))
                .order_by(AutopilotCandidate.id)
            )
        ).all()
    )


async def _close(
    db: AsyncSession, c: AutopilotCandidate, status: str, reason: str, now: datetime
) -> None:
    """Rejected, retired or promoted: its paper account stops and its profile is archived
    (both kept for the record)."""
    c.status, c.reason, c.decided_at, c.updated_at = status, reason, now, now
    if c.paper_account_id:
        acct = await db.get(PaperAccount, c.paper_account_id)
        if acct is not None:
            acct.paused = True
    if c.profile_id:
        p = await db.get(ModelProfile, c.profile_id)
        if p is not None:
            p.archived = True
    await note(
        db,
        c.user_id,
        status if status != "promoted" else "promote",
        f"#{c.id} {c.label}: {reason}",
        c.id,
        now,
    )


HISTORY_RUNS = 200  # earlier optimizer runs looked at for the memory and the trial count


async def search_history(
    db: AsyncSession, user_id: int, spec: OptimizerSpec
) -> tuple[search_memory.SearchMemory | None, int]:
    """What earlier finished optimizer runs on the same data (stock list, design and
    validation years, every stock) leave the next one (ADR 0022): the search memory, built
    from their deep searches (newest first), and how many trading-rule trials they compared,
    which the deflated-Sharpe check counts too."""
    runs = (
        await db.scalars(
            select(OptimizerRun)
            .where(OptimizerRun.user_id == user_id, OptimizerRun.status == "done")
            .order_by(OptimizerRun.id.desc())
            .limit(HISTORY_RUNS)
        )
    ).all()
    deep: list[tuple[int, Mapping[str, Any]]] = []
    trials = 0
    for r in runs:
        sp, summ = r.spec or {}, r.summary or {}
        if (
            sp.get("universe") != spec.universe
            or sp.get("design_end") != spec.design_end
            or sp.get("validation_end", 2023) != spec.validation_end
            or sp.get("max_stocks")
        ):
            continue
        checks = summ.get("checks")
        if isinstance(checks, Mapping) and isinstance(checks.get("trials"), int):
            trials += checks["trials"]
        block = summ.get("deep")
        if isinstance(block, Mapping):
            deep.append((r.id, block))
    return search_memory.build(deep), trials


def _spec(
    st: AutopilotSettings,
    champion: ModelConfig,
    champ_rules: StrategyConfig,
    snapshot: ModelConfig,
    exp: Experiment,
    seed: int,
    research_run_id: int | None = None,
) -> OptimizerSpec:
    """An experiment's optimizer settings, before the search memory and earlier trials."""
    return OptimizerSpec(
        universe=st.universe,
        size=exp.size,
        base_currency=st.base_currency,
        research_run_id=research_run_id,
        commission=st.commission,
        slippage_bps=st.slippage_bps,
        fx_fee_pct=st.fx_fee_pct,
        us_dividend_withholding_pct=TFSA_WITHHOLDING_PCT,
        deep=True,
        deep_indicators=exp.deep_indicators,
        deep_pick="lessons" if exp.source == "lessons" else "plateau",
        # A3: train trees instead (also how a machine-learning champion is fine-tuned:
        # retrained; its weights aren't used)
        ml=exp.source == "ml" or snapshot.ml is not None,
        # judged against the champion as it trades now, at a pace that keeps costs low
        champion=champion,
        champion_strategy=champ_rules,
        max_trades_per_year=MAX_TRADES_PER_YEAR,
        seed=seed,  # no two runs search the same random points
    )


async def _optimizer_run(
    db: AsyncSession,
    st: AutopilotSettings,
    c: AutopilotCandidate,
    snapshot: ModelConfig,
    exp: Experiment,
    enqueue: Enqueue,
    research_run_id: int | None = None,
) -> OptimizerRun:
    pw = await scoring.get_profile(db, st.user_id, st.champion_profile_id or 0)
    champ_rules = await _champion_rules(db, st, pw.config.horizon)
    spec = _spec(st, pw.config, champ_rules, snapshot, exp, c.id, research_run_id)
    # runs build on each other: earlier runs' best weightings, and their trials counted
    memory, prior = await search_history(db, st.user_id, spec)
    spec = spec.model_copy(update={"memory": None if spec.ml else memory, "prior_trials": prior})
    if spec.ml:
        size = exp.size + " · machine learning"
    else:
        size = exp.size + (" · deep + indicators" if exp.deep_indicators else " · deep")
    run = OptimizerRun(
        user_id=st.user_id,
        profile_id=pw.profile.id,
        model_version_id=pw.version.id,
        name=f"Autopilot #{c.id} · {c.label} · {UNIVERSES[st.universe]} · {size}"[:120],
        spec=spec.model_dump(mode="json"),
        model_config_snapshot=snapshot.model_dump(mode="json"),
        status="queued",
        stage="Waiting to start",
    )
    db.add(run)
    await db.flush()
    c.optimizer_run_id, c.status = run.id, "optimizing"
    await db.commit()
    if not await enqueue("optimizer_job", run.id):
        run.status, run.error = "failed", "Couldn't start: the job queue isn't reachable."
        run.finished_at = datetime.now(UTC)
        await db.commit()
    return run


async def _champion_rules(db: AsyncSession, st: AutopilotSettings, horizon: str) -> StrategyConfig:
    """The champion account's trading rules with the owner's cash and costs (its starting
    rules if the account is gone)."""
    acct = await db.get(PaperAccount, st.champion_account_id) if st.champion_account_id else None
    base = (
        StrategyConfig.model_validate(acct.strategy)
        if acct is not None and acct.strategy
        else starting_rules(horizon)
    )
    return _strategy(st, base)


def failed_list(gates: Sequence[Mapping[str, Any]]) -> list[str]:
    """The checks that failed. The goal checks (beat the index) and the champion checks are
    alternatives: when the goal is missed, it is named once instead of each goal check."""
    goal = [g for g in gates if g.get("group") == "goal"]
    goal_ok = all(g.get("passed") is True for g in goal)
    bad = [
        str(g["check"])
        for g in gates
        if g.get("passed") is not True
        and g.get("group") != "info"  # shown, not deciding
        and (goal_ok or g.get("group") != "goal")
    ]
    if not goal_ok:
        bad.append("Doesn't beat the index")
    return bad


def _failed_checks(gates: Sequence[dict[str, Any]]) -> str:
    bad = failed_list(gates)
    return (
        "Failed: " + "; ".join(bad[:4]) + (f" (+{len(bad) - 4} more)" if len(bad) > 4 else "") + "."
    )


async def _start_paper(
    db: AsyncSession, st: AutopilotSettings, c: AutopilotCandidate, now: datetime
) -> None:
    cfg = ModelConfig.model_validate(c.config)
    name = await _free_name(db, ModelProfile, st.user_id, f"Autopilot challenger #{c.id}")
    pw = await scoring.create_profile(
        db, st.user_id, name, cfg, note=f"Autopilot challenger #{c.id}: {c.label}"
    )
    base = (
        StrategyConfig.model_validate(c.strategy) if c.strategy else default_strategy(cfg.horizon)
    )
    acct = await _account(db, st, name, pw.profile.id, base, now)
    c.profile_id, c.paper_account_id, c.status, c.updated_at = pw.profile.id, acct.id, "paper", now
    await note(
        db,
        st.user_id,
        "paper",
        f"#{c.id} {c.label} passed the backtest checks and started paper trading in {acct.name!r}.",
        c.id,
        now,
    )


async def _exists(db: AsyncSession, account_id: int | None) -> bool:
    return account_id is not None and await db.get(PaperAccount, account_id) is not None


def index_symbol(universe: str) -> str:
    m = Market.US if universe == "sp500" else Market.TSX
    sym, market = parse_symbol(MARKETS[m].benchmark_symbol)
    return display_symbol(sym, market.value)


def _curve(perf: dict[str, Any]) -> list[tuple[date, float]]:
    return [(date.fromisoformat(p["date"]), float(p["equity"])) for p in perf["curve"]]


def _bench(perf: dict[str, Any], symbol: str) -> list[tuple[date, float]]:
    return [
        (date.fromisoformat(p["date"]), float(p["value"]))
        for p in perf["benchmarks"].get(symbol, [])
    ]


async def _judge(
    db: AsyncSession,
    st: AutopilotSettings,
    c: AutopilotCandidate,
    champ: dict[str, Any],
    now: datetime,
) -> None:
    if not c.paper_account_id or await db.get(PaperAccount, c.paper_account_id) is None:
        await _close(db, c, "rejected", "Its paper account was deleted.", now)
        return
    perf = await paper.performance(db, st.user_id, c.paper_account_id)
    sym = index_symbol(st.universe)
    as_of = now.astimezone(TORONTO).date()
    v = paper_verdict(
        _curve(perf),
        _curve(champ),
        _bench(perf, sym),
        int(perf["stats"].get("closed_trades") or 0),
        as_of,
    )
    c.paper = {
        **v.metrics,
        "decision": v.decision,
        "reasons": v.reasons,
        "as_of": as_of.isoformat(),
    }
    c.updated_at = now
    if v.decision == "wait":
        c.reason = " ".join(v.reasons)
        return
    if v.decision == "promote":
        await _promote(db, st, c, " ".join(v.reasons), now)
        return
    await _close(
        db, c, "rejected" if v.decision == "reject" else "retired", " ".join(v.reasons), now
    )


async def _promote(
    db: AsyncSession, st: AutopilotSettings, c: AutopilotCandidate, reason: str, now: datetime
) -> None:
    cfg = ModelConfig.model_validate(c.config)
    v = await scoring.save_version(
        db,
        st.user_id,
        st.champion_profile_id or 0,
        cfg,
        f"Autopilot: promoted challenger #{c.id} ({c.label})",
    )
    if st.champion_account_id and c.strategy:
        acct = await db.get(PaperAccount, st.champion_account_id)
        if acct is not None:
            acct.strategy = _strategy(st, StrategyConfig.model_validate(c.strategy)).model_dump()
    st.champion_candidate_id = c.id
    await _close(db, c, "promoted", f"Now champion version {v.version}. {reason}", now)


async def advance(
    db: AsyncSession, st: AutopilotSettings, now: datetime, enqueue: Enqueue
) -> dict[str, int]:
    """Move every active challenger one step if its runs or paper record allow."""
    counts: dict[str, int] = {}

    def bump(k: str) -> None:
        counts[k] = counts.get(k, 0) + 1

    champ = (
        await paper.performance(db, st.user_id, st.champion_account_id)
        if st.champion_account_id and await _exists(db, st.champion_account_id)
        else {"curve": [], "benchmarks": {}, "stats": {}}
    )
    for c in await _active(db, st.user_id):
        if c.status == "researching":
            rr = await db.get(ResearchRun, c.research_run_id) if c.research_run_id else None
            if rr is None or rr.status == "failed":
                await _close(
                    db, c, "rejected", f"Research run failed: {rr.error if rr else 'deleted'}", now
                )
                bump("rejected")
            elif rr.status == "done" and rr.suggested_config:
                snap = ModelConfig.model_validate(rr.suggested_config)
                exp = Experiment("research", "full", False)
                await _optimizer_run(db, st, c, snap, exp, enqueue, research_run_id=rr.id)
                await note(
                    db,
                    st.user_id,
                    "launch",
                    f"#{c.id} research done; optimizer run started.",
                    c.id,
                    now,
                )
                bump("optimizing")
        elif c.status == "optimizing":
            run = await db.get(OptimizerRun, c.optimizer_run_id) if c.optimizer_run_id else None
            if run is None or run.status == "failed":
                await _close(
                    db,
                    c,
                    "rejected",
                    f"Optimizer run failed: {run.error if run else 'deleted'}",
                    now,
                )
                bump("rejected")
            elif run.status == "done" and run.summary and run.suggested_config:
                gate = validation_gate(run.summary)
                cfg, capped = cap_untested(ModelConfig.model_validate(run.suggested_config))
                c.config = cfg.model_dump(mode="json")
                c.strategy = run.strategy
                c.gates = gate.checks
                c.validation = {
                    **gate.metrics,
                    "untested_capped": capped,
                    "untested_share": untested_share(cfg),
                }
                c.score = gate.score
                c.updated_at = now
                if gate.passed:
                    c.status = "validated"
                    c.reason = (
                        "Passed every backtest check."
                        if gate.tier == "index"
                        else "Passed the backtest checks as a clear step up from the "
                        "champion (not beating the index yet)."
                    )
                    await note(
                        db,
                        st.user_id,
                        "validated",
                        f"#{c.id} {c.label}: {c.reason}",
                        c.id,
                        now,
                    )
                    bump("validated")
                else:
                    await _close(db, c, "rejected", _failed_checks(gate.checks), now)
                    bump("rejected")
        elif c.status == "paper":
            await _judge(db, st, c, champ, now)
            bump(c.status)
    # free paper slots go to the best validated challengers
    active = await _active(db, st.user_id)
    in_paper = sum(1 for c in active if c.status == "paper")
    waiting = sorted(
        (c for c in active if c.status == "validated"),
        key=lambda c: -(c.score if c.score is not None else -1e9),
    )
    for c in waiting[: max(0, st.max_paper - in_paper)]:
        await _start_paper(db, st, c, now)
        bump("paper_started")
    await db.commit()
    return counts


# ---------------------------------------------------------------- new experiments


async def busy(db: AsyncSession, user_id: int) -> bool:
    """Only one optimizer or research run at a time, the owner's own runs included."""
    n = 0
    for model in (OptimizerRun, ResearchRun):
        n += int(
            await db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.user_id == user_id, model.status.in_(["queued", "running"]))
            )
            or 0
        )
    return n > 0


async def launch(
    db: AsyncSession, st: AutopilotSettings, now: datetime, enqueue: Enqueue
) -> AutopilotCandidate | None:
    """Start the next experiment whenever nothing else is running and it will finish before
    the app's own heavy jobs (`plan.fits`): back to back, one at a time."""
    # one tick at a time decides (a tick queued after a run can meet the cron's)
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LAUNCH_LOCK + st.user_id})
    if await busy(db, st.user_id):
        return None
    local = now.astimezone(TORONTO)
    if not fits(local, expected_minutes(await _recent_minutes(db, st.user_id))):
        return None
    rows = (
        await db.execute(
            select(
                AutopilotCandidate.source,
                AutopilotCandidate.created_at,
                AutopilotCandidate.status,
                AutopilotCandidate.reason,
            )
            .where(AutopilotCandidate.user_id == st.user_id)
            .order_by(AutopilotCandidate.id)
        )
    ).all()
    today = [r for r in rows if r[1].astimezone(TORONTO).date() == local.date()]
    if len(today) >= MAX_RUNS_PER_DAY:
        return None
    last3 = rows[-3:]
    if (
        len(last3) == 3
        and all((r[3] or "").startswith(FAILED_PREFIXES) for r in last3)
        and now - last3[-1][1] < FAILURE_PAUSE
    ):
        return None  # three failures in a row: wait, rather than fail all day
    champion = await scoring.get_profile(db, st.user_id, st.champion_profile_id or 0)
    base = champion.config
    champ_rules = await _champion_rules(db, st, base.horizon)
    earlier = await _finished_inputs(db, st.user_id, now)
    history = [r[0] for r in rows]
    skipped: list[tuple[str, Finished]] = []
    for _ in SOURCES:
        exp = next_experiment(history, local, frozenset(s for s, _f in skipped))
        if exp is None:
            return None  # every source would repeat a recent run
        label, snapshot = _starting_point(exp, base, history)
        if exp.source == "research":
            break  # its optimizer run starts from a new research run's suggestion
        spec = _spec(st, base, champ_rules, snapshot, exp, 0).model_dump(mode="json")
        same = repeat_of(inputs_key(spec, snapshot.model_dump(mode="json")), earlier, now)
        if same is None:
            break
        skipped.append((exp.source, same))
    else:
        return None
    c = AutopilotCandidate(
        user_id=st.user_id,
        source=exp.source,
        label=label,
        status="optimizing",
        created_at=now,
        updated_at=now,
    )
    db.add(c)
    await db.flush()
    if exp.source == "research":
        rr = ResearchRun(
            user_id=st.user_id,
            profile_id=champion.profile.id,
            model_version_id=champion.version.id,
            name=f"Autopilot #{c.id} · research · {UNIVERSES[st.universe]}"[:120],
            spec=ResearchSpec(universe=st.universe).model_dump(mode="json"),
            model_config_snapshot=snapshot.model_dump(mode="json"),
            status="queued",
            stage="Waiting to start",
        )
        db.add(rr)
        await db.flush()
        c.research_run_id, c.status = rr.id, "researching"
        await db.commit()
        if not await enqueue("research_job", rr.id):
            rr.status, rr.error = "failed", "Couldn't start: the job queue isn't reachable."
            rr.finished_at = datetime.now(UTC)
        what = "research run (then the optimizer)"
    else:
        run = await _optimizer_run(db, st, c, snapshot, exp, enqueue)
        if run.spec.get("ml"):
            what = f"{exp.size} optimizer run training a machine-learning model"
        else:
            kind = "lessons of the deep search" if exp.source == "lessons" else "deep search"
            what = f"{exp.size} optimizer run with {kind}" + (
                " and indicator settings" if exp.deep_indicators else ""
            )
    msg = f"#{c.id} started: {label} ({what})."
    for src, f in skipped:
        again = (f.finished_at + REPEAT_AFTER).astimezone(TORONTO).strftime("%b %-d")
        msg += (
            f" Skipped {SOURCE_LABELS[src]}: same inputs as #{f.candidate_id}, so the same "
            f"result; it runs again when its inputs change, or after {again}."
        )
    await note(db, st.user_id, "launch", msg, c.id, now)
    await db.commit()
    return c


def _starting_point(
    exp: Experiment, base: ModelConfig, history: Sequence[str]
) -> tuple[str, ModelConfig]:
    """The candidate's label and the model its run starts from."""
    if exp.source in ("tweak", "lessons", "ml"):
        # ml: the champion's readings settings (half-lives, indicators); the trees are new
        return SOURCE_LABELS[exp.source], base
    if exp.source == "classic":
        recipe, snapshot = classic_pick(base, sum(1 for s in history if s == "classic"))
        return f"Classic recipe: {recipe}", snapshot
    return SOURCE_LABELS[exp.source], all_on(base)


async def _finished_inputs(db: AsyncSession, user_id: int, now: datetime) -> list[Finished]:
    """Autopilot's optimizer runs that finished in the last REPEAT_AFTER, with the
    fingerprint of their inputs (None when the result depends on the seed)."""
    rows = (
        await db.execute(
            select(AutopilotCandidate.id, OptimizerRun)
            .join(OptimizerRun, OptimizerRun.id == AutopilotCandidate.optimizer_run_id)
            .where(
                AutopilotCandidate.user_id == user_id,
                OptimizerRun.status == "done",
                OptimizerRun.finished_at >= now - REPEAT_AFTER,
            )
        )
    ).all()
    return [
        Finished(cid, inputs_key(run.spec or {}, run.model_config_snapshot or {}), run.finished_at)
        for cid, run in rows
        if run.finished_at is not None
    ]


LAUNCH_LOCK = 7_160_000  # advisory lock key base (+ user id)
FAILED_PREFIXES = ("Optimizer run failed", "Research run failed")
FAILURE_PAUSE = timedelta(hours=6)


async def _recent_minutes(db: AsyncSession, user_id: int, n: int = 5) -> list[float]:
    """How long this user's last finished optimizer runs took."""
    rows = (
        await db.execute(
            select(OptimizerRun.started_at, OptimizerRun.finished_at)
            .where(
                OptimizerRun.user_id == user_id,
                OptimizerRun.status == "done",
                OptimizerRun.started_at.is_not(None),
                OptimizerRun.finished_at.is_not(None),
            )
            .order_by(OptimizerRun.id.desc())
            .limit(n)
        )
    ).all()
    return [(b - a).total_seconds() / 60 for a, b in rows if a is not None and b is not None]


# ---------------------------------------------------------------- the champion's record


async def champion_record(db: AsyncSession, st: AutopilotSettings) -> dict[str, Any]:
    """The champion account's paper record vs the index, and the readiness bar."""
    out: dict[str, Any] = {"index": index_symbol(st.universe)}
    perf: dict[str, Any] = {"curve": [], "benchmarks": {}, "stats": {}}
    if st.champion_account_id and await _exists(db, st.champion_account_id):
        perf = await paper.performance(db, st.user_id, st.champion_account_id)
    curve, bench = _curve(perf), _bench(perf, out["index"])
    rc, ri = returns(curve), returns(bench)
    days = sorted(set(rc) & set(ri))
    p_i = prob_better([rc[d] - ri[d] for d in days])
    sessions = len(curve)
    ret = (curve[-1][1] / curve[0][1] - 1) * 100 if len(curve) > 1 else None
    iret = (bench[-1][1] / bench[0][1] - 1) * 100 if len(bench) > 1 else None
    yearly = None
    if ret is not None and iret is not None and sessions >= 20:
        yearly = (ret - iret) * 252 / sessions
    backtest = None
    if st.champion_candidate_id:
        c = await db.get(AutopilotCandidate, st.champion_candidate_id)
        if c is not None and c.validation:
            v = c.validation.get("excess_cagr")
            backtest = float(v) if isinstance(v, int | float) else None
    closed = int(perf["stats"].get("closed_trades") or 0)
    out.update(
        performance=perf,
        sessions=sessions,
        return_pct=ret,
        index_return_pct=iret,
        prob_vs_index=p_i,
        max_drawdown_pct=max_drawdown_pct([v for _, v in curve]) if curve else None,
        closed_trades=closed,
        paper_excess_yearly=yearly,
        backtest_excess_yearly=backtest,
        readiness=readiness(sessions, closed, p_i, yearly, backtest),
    )
    return out


def candidate_out(c: AutopilotCandidate) -> dict[str, Any]:
    return {
        "id": c.id,
        "source": c.source,
        "label": c.label,
        "status": c.status,
        "status_words": STATUS_WORDS.get(c.status, c.status),
        "research_run_id": c.research_run_id,
        "optimizer_run_id": c.optimizer_run_id,
        "profile_id": c.profile_id,
        "paper_account_id": c.paper_account_id,
        "score": c.score,
        "validation": c.validation,
        "gates": c.gates,
        "paper": c.paper,
        "reason": c.reason,
        "created_at": c.created_at.isoformat(),
        "decided_at": c.decided_at.isoformat() if c.decided_at else None,
    }


async def overview(db: AsyncSession, user_id: int, now: datetime | None = None) -> dict[str, Any]:
    st = await get_settings(db, user_id)
    out: dict[str, Any] = {
        "progress": await progress_report(db, st, now or datetime.now(UTC)),
        "settings": settings_out(st),
        "universes": UNIVERSES,
        "rules": {
            "max_drawdown_pct": MAX_DRAWDOWN_PCT,
            "drawdown_margin": DRAWDOWN_MARGIN,
            "max_trades_per_year": MAX_TRADES_PER_YEAR,
            "champion_margin": CHAMPION_MARGIN,
            "max_runs_per_day": MAX_RUNS_PER_DAY,
            "untested_cap": UNTESTED_CAP,
            "min_paper_sessions": MIN_PAPER_SESSIONS,
            "max_paper_sessions": MAX_PAPER_SESSIONS,
            "min_paper_trades": MIN_PAPER_TRADES,
            "promote_vs_champion": PROMOTE_VS_CHAMPION,
            "promote_vs_index": PROMOTE_VS_INDEX,
        },
        "champion": None,
    }
    if st.champion_profile_id:
        try:
            pw = await scoring.get_profile(db, user_id, st.champion_profile_id)
        except scoring.ProfileError:
            pw = None
        if pw is not None:
            acct = (
                await db.get(PaperAccount, st.champion_account_id)
                if st.champion_account_id
                else None
            )
            promoted = (
                await db.get(AutopilotCandidate, st.champion_candidate_id)
                if st.champion_candidate_id
                else None
            )
            out["champion"] = {
                "profile_id": pw.profile.id,
                "name": pw.profile.name,
                "version": pw.version.version,
                "since": pw.version.created_at.isoformat() if pw.version.created_at else None,
                "note": pw.version.note,
                "weights": explain.weights(pw.config),
                "sentences": explain.sentences(pw.config),
                "untested_share": untested_share(pw.config),
                "strategy": acct.strategy if acct else None,
                "account_id": acct.id if acct else None,
                "account_name": acct.name if acct else None,
                "promoted_from": candidate_out(promoted) if promoted else None,
                **await champion_record(db, st),
            }
    cands = (
        await db.scalars(
            select(AutopilotCandidate)
            .where(AutopilotCandidate.user_id == user_id)
            .order_by(AutopilotCandidate.id.desc())
            .limit(100)
        )
    ).all()
    out["candidates"] = [candidate_out(c) for c in cands]
    logs = (
        await db.scalars(
            select(AutopilotLog)
            .where(AutopilotLog.user_id == user_id)
            .order_by(AutopilotLog.id.desc())
            .limit(100)
        )
    ).all()
    out["log"] = [
        {
            "at": e.at.isoformat(),
            "kind": e.kind,
            "message": e.message,
            "candidate_id": e.candidate_id,
        }
        for e in logs
    ]
    out["running"] = await running(db, user_id)
    return out


async def running(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    live = ["queued", "running"]
    opt = (
        await db.scalars(
            select(OptimizerRun).where(
                OptimizerRun.user_id == user_id, OptimizerRun.status.in_(live)
            )
        )
    ).all()
    res = (
        await db.scalars(
            select(ResearchRun).where(ResearchRun.user_id == user_id, ResearchRun.status.in_(live))
        )
    ).all()
    rows: list[tuple[str, OptimizerRun | ResearchRun]] = [("optimizer", r) for r in opt]
    rows += [("research", r) for r in res]
    return [
        {
            "kind": kind,
            "id": r.id,
            "name": r.name,
            "status": r.status,
            "stage": r.stage,
            "progress": r.progress,
        }
        for kind, r in rows
    ]


# ---------------------------------------------------------------- summaries


def _period(kind: str, local: datetime) -> tuple[str, date, date] | None:
    """(key label, first day, last day) of the period a summary covers, if one is due now.
    Daily: weeknights after paper trading; weekly: Saturday afternoon; monthly: the first
    three days of a month, about the month before."""
    d = local.date()
    if kind == "daily":
        return (d.isoformat(), d, d) if local.weekday() < 5 and local.hour >= 20 else None
    if kind == "weekly":
        if local.weekday() != 5 or local.hour < 13:
            return None
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}", d - timedelta(days=5), d
    if d.day > 3:
        return None
    last = d.replace(day=1) - timedelta(days=1)
    return f"{last.year}-{last.month:02d}", last.replace(day=1), last


def _change(series: Sequence[tuple[date, float]], first: date, last: date) -> float | None:
    before = [v for d, v in series if d < first]
    inside = [v for d, v in series if first <= d <= last]
    if not inside:
        return None
    b0 = before[-1] if before else None
    if b0 is None or b0 <= 0:
        return None
    return (inside[-1] / b0 - 1) * 100


async def summary_data(
    db: AsyncSession,
    st: AutopilotSettings,
    kind: str,
    label: str,
    first: date,
    last: date,
    now: datetime,
) -> SummaryData:
    rec = await champion_record(db, st)
    perf = rec["performance"]
    curve, bench = _curve(perf), _bench(perf, rec["index"])
    pw = await scoring.get_profile(db, st.user_id, st.champion_profile_id or 0)
    tz = TORONTO
    start = datetime.combine(first, datetime.min.time(), tz)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tz)
    trades = holdings = 0
    if st.champion_account_id:
        trades = int(
            await db.scalar(
                select(func.count())
                .select_from(PaperOrder)
                .where(
                    PaperOrder.account_id == st.champion_account_id,
                    PaperOrder.status == "filled",
                    PaperOrder.side.in_(["buy", "sell"]),
                    PaperOrder.filled_at >= start,
                    PaperOrder.filled_at < end,
                )
            )
            or 0
        )
        holdings = int(
            await db.scalar(
                select(func.count())
                .select_from(PaperPosition)
                .where(PaperPosition.account_id == st.champion_account_id)
            )
            or 0
        )
    events = (
        await db.scalars(
            select(AutopilotLog.message)
            .where(
                AutopilotLog.user_id == st.user_id,
                AutopilotLog.at >= start,
                AutopilotLog.at < max(end, now),
            )
            .order_by(AutopilotLog.id)
        )
    ).all()
    standings = [
        Standing(f"#{c.id} {c.label}", STATUS_WORDS.get(c.status, c.status), c.reason or "")
        for c in await _active(db, st.user_id)
    ]
    run = await running(db, st.user_id)
    return SummaryData(
        period=kind,
        label=label,
        champion=f"{pw.profile.name} v{pw.version.version}",
        currency=st.base_currency,
        index_symbol=rec["index"],
        ret_period=_change(curve, first, last),
        ret_since=rec["return_pct"],
        index_period=_change(bench, first, last),
        index_since=rec["index_return_pct"],
        trades_period=trades,
        holdings=holdings,
        drawdown=rec["max_drawdown_pct"],
        challengers=standings,
        events=list(events),
        running=f"{run[0]['name']} ({run[0]['stage'] or run[0]['status']})" if run else None,
        readiness=rec["readiness"],
        weights=explain.sentences(pw.config),
        progress=(
            prog.summary_lines(await progress_report(db, st, now)) if kind != "daily" else []
        ),
    )


async def queue_summaries(db: AsyncSession, st: AutopilotSettings, now: datetime) -> list[str]:
    """Store due summaries as pending alerts (one per period), sent by the alert delivery."""
    alert_settings = await get_settings_row(db, st.user_id)
    local = now.astimezone(zone(alert_settings.timezone))
    queued = []
    for kind in ("daily", "weekly", "monthly"):
        p = _period(kind, local)
        if p is None:
            continue
        label, first, last = p
        if kind == "monthly" and (
            st.enabled_at is None or st.enabled_at.astimezone(local.tzinfo).date() > last
        ):
            continue
        key = f"autopilot:{kind}:{label}"
        title, body = build(await summary_data(db, st, kind, label, first, last, now))
        stored = await store_candidates(
            db,
            st.user_id,
            [
                Candidate(
                    key=key,
                    kind="autopilot",
                    rule_id=None,
                    security_id=None,
                    title=title,
                    body=body,
                    url=None,
                    available_at=now,
                )
            ],
            now,
        )
        if stored:
            queued.append(key)
    return queued


# ---------------------------------------------------------------- progress toward the goal

PASSED_STATUSES = ("validated", "paper", "promoted")


def _dict(v: object) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _record(c: AutopilotCandidate, run: OptimizerRun | None) -> prog.Record:
    summary = (run.summary or {}) if run is not None else {}
    checks = _dict(summary.get("checks"))
    shares: dict[str, float] = {}
    if c.config:
        try:
            w = explain.weights(ModelConfig.model_validate(c.config), top=1000)
            shares = {str(g["group"]): float(g["share"]) for g in w["groups"]}
        except ValueError:
            shares = {}
    gates = c.gates or []
    judged = bool(gates)
    passed = judged and (
        c.status in PASSED_STATUSES or (c.status in ("rejected", "retired") and bool(c.paper))
    )
    tier = (c.validation or {}).get("tier")
    design = _dict(checks.get("design")).get("excess_cagr")
    rand = _dict(checks.get("random")).get("median_sharpe")
    return prog.Record(
        id=c.id,
        created_at=c.created_at,
        source=c.source,
        status=c.status,
        reason=c.reason or "",
        failed_run=(c.reason or "").startswith(FAILED_PREFIXES),
        judged=judged,
        passed=passed,
        tier=str(tier) if tier else None,
        score=c.score,
        design_excess=float(design) if isinstance(design, int | float) else None,
        random_median=float(rand) if isinstance(rand, int | float) else None,
        failed_checks=failed_list(gates) if judged and not passed else (),
        shares=shares,
        finished_at=run.finished_at if run is not None else None,
    )


async def progress_report(db: AsyncSession, st: AutopilotSettings, now: datetime) -> dict[str, Any]:
    """Whether Autopilot is working toward the goal (autopilot/progress.py)."""
    cands = (
        await db.scalars(
            select(AutopilotCandidate)
            .where(AutopilotCandidate.user_id == st.user_id)
            .order_by(AutopilotCandidate.id)
        )
    ).all()
    run_ids = [c.optimizer_run_id for c in cands if c.optimizer_run_id]
    runs = {
        r.id: r
        for r in (await db.scalars(select(OptimizerRun).where(OptimizerRun.id.in_(run_ids)))).all()
    }
    recs = [_record(c, runs.get(c.optimizer_run_id) if c.optimizer_run_id else None) for c in cands]
    rec = await champion_record(db, st)
    champ_excess = None
    for c in reversed(cands):
        r = runs.get(c.optimizer_run_id) if c.optimizer_run_id else None
        ck = _dict((r.summary or {}).get("checks")) if r is not None else {}
        if ck.get("baseline") == "champion":
            v = _dict(ck.get("current_validation")).get("excess_cagr")
            champ_excess = float(v) if isinstance(v, int | float) else None
            break
    champ = prog.Champion(
        sessions=int(rec.get("sessions") or 0),
        return_pct=rec.get("return_pct"),
        index_return_pct=rec.get("index_return_pct"),
        validation_excess=champ_excess,
    )
    return prog.assess(recs, champ, now, st.enabled_at)


async def queue_progress_alerts(
    db: AsyncSession, st: AutopilotSettings, report: Mapping[str, Any], now: datetime
) -> list[str]:
    """Each problem the progress checks find goes to Discord once a week."""
    week = now.astimezone(TORONTO).strftime("%G-W%V")
    out = []
    for f in report.get("findings") or []:
        if f["status"] != prog.PROBLEM:
            continue
        key = f"autopilot:progress:{f['key']}:{week}"
        stored = await store_candidates(
            db,
            st.user_id,
            [
                Candidate(
                    key=key,
                    kind="autopilot",
                    rule_id=None,
                    security_id=None,
                    title=f"Autopilot needs attention: {f['title']}",
                    body=f"**Autopilot needs attention: {f['title']}**\n{f['detail']}",
                    url=None,
                    available_at=now,
                )
            ],
            now,
        )
        if stored:
            out.append(key)
    return out


# ---------------------------------------------------------------- the job


TICK_LOCK = 7_170_000  # advisory lock key base (+ user id)


@asynccontextmanager
async def _one_tick_at_a_time(user_id: int) -> AsyncIterator[None]:
    """Ticks overlap: the half-hourly cron, and one queued after every finished run (a
    duplicate copy of a run's job queues one too). Two ticks at once both saw the same
    finished run and judged it twice. The lock is held on a connection of its own, because
    a tick commits many times along the way; it is released if the worker dies."""
    async with get_engine().connect() as conn:
        key = {"k": TICK_LOCK + user_id}
        await conn.execute(text("SELECT pg_advisory_lock(:k)"), key)
        await conn.commit()
        try:
            yield
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:k)"), key)
            await conn.commit()


async def tick(db: AsyncSession, user_id: int, now: datetime, enqueue: Enqueue) -> dict[str, Any]:
    async with _one_tick_at_a_time(user_id):
        return await _tick(db, user_id, now, enqueue)


async def _tick(db: AsyncSession, user_id: int, now: datetime, enqueue: Enqueue) -> dict[str, Any]:
    st = await get_settings(db, user_id)
    if not st.enabled:
        return {"skipped": "off"}
    await ensure_champion(db, st, now)
    moved = await advance(db, st, now, enqueue)
    started = await launch(db, st, now, enqueue)
    summaries = await queue_summaries(db, st, now)
    summaries += await queue_progress_alerts(db, st, await progress_report(db, st, now), now)
    st.last_tick_at, st.last_error = now, None
    await db.commit()
    return {"moved": moved, "started": started.id if started else None, "summaries": summaries}


async def run_autopilot(
    db: AsyncSession, enqueue: Enqueue, now: datetime | None = None
) -> dict[str, Any]:
    """Every user with Autopilot on; one user's error doesn't stop the others."""
    now = now or datetime.now(UTC)
    ids = (
        await db.scalars(
            select(AutopilotSettings.user_id).where(AutopilotSettings.enabled.is_(True))
        )
    ).all()
    out: dict[str, Any] = {"users": len(ids), "errors": {}}
    for uid in ids:
        try:
            out[str(uid)] = await tick(db, uid, now, enqueue)
        except Exception as exc:
            log.exception("autopilot failed for user %s", uid)
            await db.rollback()
            st = await db.get(AutopilotSettings, uid)
            if st is not None:
                st.last_error = f"{type(exc).__name__}: {exc}"[:300]
                await db.commit()
            out["errors"][str(uid)] = f"{type(exc).__name__}: {exc}"[:300]
    return out
