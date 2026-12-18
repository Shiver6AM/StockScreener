"""Run a saved backtest: pick the stocks, load their history from the database in batches,
rebuild and score it (in worker processes), simulate, and store the report."""

import asyncio
import logging
import math
import multiprocessing
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import polars as pl
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.config import BacktestSpec
from stockscreener.backtest.history import (
    Prepared,
    PriceSeries,
    SecurityInputs,
    prepare,
    price_series,
)
from stockscreener.backtest.report import (
    RunContext,
    event_report,
    portfolio_report,
    time_machine_report,
)
from stockscreener.backtest.simulate import FxTable
from stockscreener.config import get_settings
from stockscreener.db.models import (
    BacktestRun,
    ModelVersion,
    Security,
    Signal,
    UniverseList,
    UniverseMember,
    Watchlist,
    WatchlistItem,
)
from stockscreener.fundamentals.signals import SECTOR_VALUE_SIGNAL
from stockscreener.ingestion.fundamental_signals import load_facts, load_fx, load_trades
from stockscreener.ingestion.membership_history import load_coverage
from stockscreener.markets import MARKETS, Market, parse_symbol
from stockscreener.news.signals import NEWS_EVENT_PREFIX
from stockscreener.prices import load_bars
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.data import load_earnings, load_fx_obs, load_news, security_ref
from stockscreener.scoring.engine import NEWS_LOOKBACK_DAYS
from stockscreener.scoring.pit import TORONTO, FxObs, SignalObs

log = logging.getLogger(__name__)

BATCH = 25
# PIT join dates are only published for the S&P 500 (see report.SURVIVORSHIP)
PIT_MEMBERSHIP = {"sp500": True, "tsx60": False, "tsxcomp": False}
Membership = list[tuple[date, date | None]] | None


class BacktestError(ValueError):
    pass


def benchmark_ids() -> list[tuple[str, Market]]:
    return [parse_symbol(MARKETS[m].benchmark_symbol) for m in Market]


async def resolve_universe(
    db: AsyncSession, user_id: int, spec: BacktestSpec
) -> tuple[list[Security], dict[int, Membership]]:
    bench = benchmark_ids()
    not_bench = ~or_(*[(Security.symbol == s) & (Security.market == m.value) for s, m in bench])
    membership: dict[int, Membership] = {}
    if spec.universe == "symbols":
        secs = []
        for text in spec.symbols:
            try:
                sym, market = parse_symbol(text)
            except ValueError as exc:
                raise BacktestError(str(exc)) from exc
            sec = await db.scalar(
                select(Security).where(Security.symbol == sym, Security.market == market.value)
            )
            if sec is None:
                raise BacktestError(f"{text} isn't tracked yet: add it to a watchlist first.")
            secs.append(sec)
        return list({s.id: s for s in secs}.values()), {s.id: None for s in secs}
    if spec.universe in ("sp500", "tsx60", "tsxcomp"):
        rows = (
            await db.execute(
                select(Security, UniverseMember.valid_from, UniverseMember.valid_to)
                .join(UniverseMember, UniverseMember.security_id == Security.id)
                .join(UniverseList, UniverseList.id == UniverseMember.list_id)
                .where(UniverseList.slug == spec.universe, not_bench)
            )
        ).all()
        secs_by_id: dict[int, Security] = {}
        for sec, a, b in rows:
            secs_by_id[sec.id] = sec
            if PIT_MEMBERSHIP[spec.universe]:
                current = membership.get(sec.id) or []
                membership[sec.id] = [*current, (a, b)]
            else:
                membership[sec.id] = None
        return list(secs_by_id.values()), membership
    if spec.universe == "watchlist":
        stmt = (
            select(Security)
            .join(WatchlistItem, WatchlistItem.security_id == Security.id)
            .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
            .where(Watchlist.user_id == user_id)
            .distinct()
        )
    else:
        stmt = select(Security).where(not_bench)
    secs = list((await db.scalars(stmt)).all())
    return secs, {s.id: None for s in secs}


async def load_inputs(
    db: AsyncSession, secs: Sequence[Security], start: date, end: date
) -> list[SecurityInputs]:
    ids = [s.id for s in secs]
    until = datetime.combine(end + timedelta(days=1), time(9, 0), TORONTO)  # after end's close
    start_dt = datetime.combine(start, time(0), TORONTO)
    news = await load_news(db, ids, start_dt - timedelta(days=NEWS_LOOKBACK_DAYS + 2), until)
    earnings = await load_earnings(db, ids, start - timedelta(days=1), until)
    ev_rows = (
        await db.execute(
            select(
                Signal.security_id,
                Signal.signal_type,
                Signal.date,
                Signal.score,
                Signal.value,
                Signal.available_at,
            ).where(
                Signal.security_id.in_(ids),
                Signal.date >= start - timedelta(days=90),
                Signal.date <= end,
                Signal.available_at <= until,
                or_(
                    Signal.signal_type == "event.earnings_surprise",
                    Signal.signal_type == SECTOR_VALUE_SIGNAL.key,  # cross-sectional (R3)
                    Signal.signal_type.startswith(NEWS_EVENT_PREFIX),
                ),
            )
        )
    ).all()
    events: dict[int, list[SignalObs]] = {i: [] for i in ids}
    for sid, st, d, sc, val, avail in ev_rows:
        events[sid].append(SignalObs(st, d, float(sc), val, avail))
    out = []
    for s in secs:
        out.append(
            SecurityInputs(
                ref=security_ref(s),
                sector=s.sector,
                bars=await load_bars(db, s.id, end=end + timedelta(days=200)),
                facts=await load_facts(db, s.id),
                trades=await load_trades(db, s.id),
                db_events=events[s.id],
                news=news[s.id],
                earnings=earnings[s.id],
            )
        )
    return out


@dataclass
class _Shared:
    benchmarks: dict[str, pl.DataFrame]
    fx_frame: pl.DataFrame
    fx_obs: list[FxObs]
    start: date
    end: date
    config: ModelConfig


_SHARED: _Shared | None = None


def _init_worker(shared: _Shared) -> None:
    global _SHARED
    _SHARED = shared


def _prepare_one(inp: SecurityInputs) -> Prepared:
    s = _SHARED
    if s is None:
        raise RuntimeError("worker not initialised")
    return prepare(
        inp, s.benchmarks.get(inp.ref.market), s.fx_frame, s.fx_obs, s.start, s.end, s.config
    )


def _executor(shared: _Shared, workers: int) -> Executor | None:
    if workers <= 1:
        _init_worker(shared)
        return None
    return ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init_worker,
        initargs=(shared,),
    )


async def load_benchmarks(db: AsyncSession) -> dict[str, pl.DataFrame]:
    out = {}
    for sym, market in benchmark_ids():
        sec = await db.scalar(
            select(Security).where(Security.symbol == sym, Security.market == market.value)
        )
        if sec is not None:
            bars = await load_bars(db, sec.id)
            if bars.height:
                out[market.value] = bars
    return out


async def prepare_all(
    db: AsyncSession,
    secs: Sequence[Security],
    spec: BacktestSpec,
    config: ModelConfig,
    progress: Callable[[float, str], Awaitable[None]] | None = None,
    workers: int | None = None,
) -> tuple[list[Prepared], dict[str, PriceSeries], FxTable]:
    """Rebuild and score every security for [spec.start, spec.end]."""
    bench_bars = await load_benchmarks(db)
    fx_frame = await load_fx(db)
    until = datetime.combine(spec.end + timedelta(days=200), time(0), TORONTO)
    fx_obs = await load_fx_obs(db, spec.start - timedelta(days=400), until)
    shared = _Shared(bench_bars, fx_frame, fx_obs, spec.start, spec.end, config)
    workers = get_settings().backtest_workers if workers is None else workers
    ex = _executor(shared, workers)
    loop = asyncio.get_running_loop()
    prepared: list[Prepared] = []
    try:
        for i in range(0, len(secs), BATCH):
            chunk = secs[i : i + BATCH]
            inputs = await load_inputs(db, chunk, spec.start, spec.end)
            if ex is None:
                for inp in inputs:
                    prepared.append(_prepare_one(inp))
                    await asyncio.sleep(0)
            else:
                prepared += await asyncio.gather(
                    *[loop.run_in_executor(ex, _prepare_one, inp) for inp in inputs]
                )
            if progress:
                done = min(i + BATCH, len(secs))
                frac = 0.05 + 0.85 * done / max(len(secs), 1)
                await progress(frac, f"Scored {done} of {len(secs)} stocks")
    finally:
        if ex is not None:
            ex.shutdown(cancel_futures=True)
    benchmarks = {m: price_series(b) for m, b in bench_bars.items()}
    return [p for p in prepared if p.scores.dates], benchmarks, FxTable(fx_obs)


async def _context(db: AsyncSession, run: BacktestRun, spec: BacktestSpec, n: int) -> RunContext:
    saved = None
    if run.model_version_id:
        saved = await db.scalar(
            select(ModelVersion.created_at).where(ModelVersion.id == run.model_version_id)
        )
    overlapping = 0
    if run.profile_id and run.mode == "portfolio":
        others = (
            await db.scalars(
                select(BacktestRun.spec).where(
                    BacktestRun.user_id == run.user_id,
                    BacktestRun.profile_id == run.profile_id,
                    BacktestRun.mode == "portfolio",
                    BacktestRun.status == "done",
                    BacktestRun.id != run.id,
                )
            )
        ).all()
        for o in others:
            try:
                a, b = date.fromisoformat(str(o["start"])), date.fromisoformat(str(o["end"]))
            except (KeyError, ValueError):
                continue
            if a <= spec.end and spec.start <= b:
                overlapping += 1
    return RunContext(version_saved_at=saved, overlapping_runs=overlapping, requested=n)


_LOCK = asyncio.Semaphore(1)  # one backtest at a time per worker: they're CPU heavy


async def execute(db: AsyncSession, run_id: int) -> None:
    run = await db.get(BacktestRun, run_id)
    if run is None or run.status not in ("queued", "running"):
        return
    async with _LOCK:
        # A run can be queued twice (a restart re-queues it, and the job queue may retry it
        # too); the second copy waits here while the first runs and must not run it again.
        await db.refresh(run)
        if run.status not in ("queued", "running"):
            return
        run.status, run.started_at, run.stage = "running", datetime.now(UTC), "Loading data"
        await db.commit()

        live = run

        async def progress(frac: float, stage: str) -> None:
            live.progress, live.stage = round(frac, 3), stage
            await db.commit()

        try:
            spec = BacktestSpec.model_validate(run.spec)
            config = ModelConfig.model_validate(run.model_config_snapshot)
            secs, membership = await resolve_universe(db, run.user_id, spec)
            if not secs:
                raise BacktestError("No stocks in that universe yet.")
            prepared, benchmarks, fx = await prepare_all(db, secs, spec, config, progress)
            if not prepared:
                raise BacktestError("None of these stocks has prices in that period.")
            await progress(0.92, "Simulating and measuring")
            ctx = await _context(db, run, spec, len(secs))
            ctx.names = {s.id: s.name for s in secs}
            ctx.membership = await load_coverage(db, spec.universe, spec.start, spec.end)
            if spec.mode == "portfolio":
                results = portfolio_report(prepared, membership, benchmarks, fx, spec, config, ctx)
            elif spec.mode == "event_study":
                results = event_report(prepared, benchmarks, spec, config, ctx)
            else:
                results = time_machine_report(prepared, benchmarks, spec, config, ctx)
            run.results, run.status, run.progress, run.stage = (
                json_safe(results),
                "done",
                1.0,
                "Done",
            )
            run.finished_at = datetime.now(UTC)
            await db.commit()
            return
        except Exception as exc:
            log.exception("backtest %s failed", run_id)
            await db.rollback()
            run = await db.get(BacktestRun, run_id)
            if run is None:
                return
            run.status = "failed"
            run.error = (
                str(exc)[:2000]
                if isinstance(exc, BacktestError)
                else (
                    f"Something went wrong ({type(exc).__name__}). Details are in the worker log."
                )
            )
            run.stage = "Failed"
        run.finished_at = datetime.now(UTC)
        await db.commit()


def json_safe(x: Any) -> Any:
    """Postgres JSON rejects NaN and infinity: store them as null (shown as "-")."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: json_safe(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [json_safe(v) for v in x]
    return x


async def count_running(db: AsyncSession, user_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(BacktestRun)
            .where(BacktestRun.user_id == user_id, BacktestRun.status.in_(["queued", "running"]))
        )
        or 0
    )


async def requeue_interrupted() -> list[int]:
    """Runs left 'queued' or 'running' when the worker stopped: reset them to queued."""
    from stockscreener.db.session import get_sessionmaker

    async with get_sessionmaker()() as db:
        runs = (
            await db.scalars(
                select(BacktestRun).where(BacktestRun.status.in_(["queued", "running"]))
            )
        ).all()
        for r in runs:
            r.status, r.progress, r.stage = "queued", 0.0, "Waiting (restarted)"
        await db.commit()
        return [r.id for r in runs]
