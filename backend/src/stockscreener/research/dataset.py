"""The research dataset (docs/MODEL_OPTIMIZATION.md §4a): one row per stock x sampled session.

Built with the backtester's causal history rebuild and `score()` through a
`PointInTimeView`, so every reading is what was known at that session's close:

- `sig:<signal>`: each signal's reading as the model sees it (-1..+1; events faded with the
  model's half-life; stale readings left out), from the model with everything switched on.
- `raw:<signal>`: the underlying value of continuous signals (e.g. the RSI itself).
- `composite`, `cat:<category>`, `rating`, `confidence`: the model being studied, as it is.
- `fwd<h>`: return bought at the next open and sold at the close h sessions later
  (dividend-adjusted, local currency); `fwd<h>_xb` minus the benchmark, `fwd<h>_xs` minus the
  average of the same market and sector that day. These are the *labels*: future by design.
- Context: market, sector, index membership that day, 63-day volatility, average daily
  traded value in USD, and the benchmark's regime (above its 200-day average, high volatility).
"""

import asyncio
import math
import multiprocessing
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import numpy as np
import polars as pl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.history import (
    PriceSeries,
    SecurityInputs,
    build_pit,
    price_series,
)
from stockscreener.backtest.service import (
    PIT_MEMBERSHIP,
    Membership,
    benchmark_ids,
    load_benchmarks,
    load_inputs,
)
from stockscreener.config import get_settings
from stockscreener.db.models import Security, UniverseList, UniverseMember
from stockscreener.ingestion.fundamental_signals import load_fx
from stockscreener.markets import session_close_utc, sessions
from stockscreener.research.config import HORIZONS, ResearchError, ResearchSpec, all_on
from stockscreener.resources import background_priority
from stockscreener.scoring.catalog import CATEGORIES, catalog_by_type, is_event_type
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.data import load_fx_obs
from stockscreener.scoring.engine import score
from stockscreener.scoring.pit import TORONTO, FxObs

SIG, RAW, CAT = "sig:", "raw:", "cat:"
BATCH = 25
VOL_WINDOW = 63


def fwd_col(h: int, kind: str = "") -> str:
    return f"fwd{h}{kind}"


def signal_columns(df: pl.DataFrame) -> list[str]:
    return [c for c in df.columns if c.startswith(SIG)]


def forward_returns(p: PriceSeries, i: int, horizons: Sequence[int]) -> dict[str, float | None]:
    """Bought at the next session's open, sold at the close `h` sessions after day i."""
    out: dict[str, float | None] = {}
    n = len(p.dates)
    for h in horizons:
        if i + h >= n or i + 1 >= n:
            out[fwd_col(h)] = None
            continue
        entry = float(p.open[i + 1])
        out[fwd_col(h)] = float(p.close[i + h]) / entry - 1 if entry > 0 else None
    return out


def trailing_vol(p: PriceSeries, i: int, window: int = VOL_WINDOW) -> float | None:
    if i < window:
        return None
    c = p.close[i - window : i + 1]
    r = np.diff(np.log(c))
    r = r[np.isfinite(r)]
    return float(r.std(ddof=1) * math.sqrt(252)) if r.size > 10 else None


def in_membership(membership: Membership, d: date) -> bool:
    if membership is None:
        return True
    return any(a <= d and (b is None or d < b) for a, b in membership)


def sample_days(market: str, start: date, end: date, step: int) -> list[date]:
    """Every `step`-th session of the market's calendar, the same dates for every stock."""
    return sessions(market, start, end)[::step]


def security_rows(
    inp: SecurityInputs,
    benchmark: pl.DataFrame | None,
    fx_frame: pl.DataFrame | None,
    fx_obs: list[FxObs],
    days: list[date],
    config: ModelConfig,
    membership: Membership,
) -> list[dict[str, Any]]:
    """One security's rows. Readings come only from `score()` on a point-in-time view."""
    if not days:
        return []
    everything = all_on(config)
    prices = price_series(inp.bars)
    pit, _ = build_pit(inp, benchmark, fx_frame, fx_obs, days[0], days[-1], everything)
    catalog = catalog_by_type()
    ref = inp.ref
    rows: list[dict[str, Any]] = []
    for d in days:
        i = prices.index.get(d)
        if i is None:
            continue
        as_of = session_close_utc(ref.market, d)
        view = pit.view(as_of)
        full = score(ref, as_of, view, everything)
        model = score(ref, as_of, view, config)
        row: dict[str, Any] = {
            "date": d,
            "security_id": ref.id,
            "symbol": ref.symbol,
            "market": ref.market,
            "sector": inp.sector or "Unknown",
            "in_universe": in_membership(membership, d),
            "composite": model.composite,
            "rating": model.rating,
            "confidence": model.confidence,
        }
        for c in model.categories:
            row[CAT + c.key] = c.score
        for ct in full.contributions:
            row[SIG + ct.signal_type] = ct.signal_score
            entry = catalog.get(ct.signal_type)
            if entry is not None and entry.kind == "continuous" and ct.evidence:
                v = ct.evidence[0].get("value")
                if isinstance(v, int | float) and math.isfinite(v):
                    row[RAW + ct.signal_type] = float(v)
        traded, usd = view.avg_traded_value(), view.usd_per_unit(ref.currency)
        row["adv_usd"] = traded * usd if traded is not None and usd is not None else None
        row["vol63"] = trailing_vol(prices, i)
        row.update(forward_returns(prices, i, HORIZONS))
        rows.append(row)
    return rows


def benchmark_frame(market: str, bars: pl.DataFrame) -> pl.DataFrame:
    """Per session: the benchmark's forward returns (same convention as stocks) and regime.

    Regime uses only data up to that day: above its 200-session average, and 63-day
    volatility above its own expanding median."""
    p = price_series(bars)
    if not p.dates:
        return pl.DataFrame()
    close = p.close
    sma = pl.Series(close).rolling_mean(200).to_numpy()
    rows = []
    vols: list[float] = []
    for i, d in enumerate(p.dates):
        v = trailing_vol(p, i)
        med = float(np.median(vols)) if vols else None
        row: dict[str, Any] = {
            "market": market,
            "date": d,
            "bench_above_200": bool(close[i] > sma[i]) if np.isfinite(sma[i]) else None,
            "bench_vol_high": (v > med) if v is not None and med is not None else None,
        }
        if v is not None:
            vols.append(v)
        for k, val in forward_returns(p, i, HORIZONS).items():
            row["b_" + k] = val
        rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None)


def finish(rows: pl.DataFrame, benches: list[pl.DataFrame]) -> pl.DataFrame:
    """Join benchmark data; add excess and sector-relative returns; no-event = 0."""
    if rows.is_empty():
        return rows
    df = rows
    good = [b for b in benches if not b.is_empty()]
    if good:
        bench = pl.concat(good, how="diagonal_relaxed")
        df = df.join(bench, on=["market", "date"], how="left")
    for h in HORIZONS:
        f = fwd_col(h)
        if f not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=pl.Float64).alias(f))
        b = "b_" + f
        xb = (pl.col(f) - pl.col(b)) if b in df.columns else pl.lit(None, dtype=pl.Float64)
        df = df.with_columns(
            xb.alias(fwd_col(h, "_xb")),
            (pl.col(f) - pl.col(f).mean().over("date", "market", "sector")).alias(
                fwd_col(h, "_xs")
            ),
        )
    df = df.drop([c for c in df.columns if c.startswith("b_fwd")])
    # every catalog signal gets a column, so the layout never depends on what happened later
    missing = [SIG + k for k in catalog_by_type() if SIG + k not in df.columns]
    if missing:
        df = df.with_columns([pl.lit(None, dtype=pl.Float64).alias(c) for c in missing])
    events = [c for c in signal_columns(df) if is_event_type(c[len(SIG) :])]
    if events:
        df = df.with_columns([pl.col(c).fill_null(0.0) for c in events])
    lead = ["date", "security_id", "symbol", "market", "sector", "in_universe"]
    return df.select(lead + sorted(c for c in df.columns if c not in lead)).sort(
        "date", "security_id"
    )


def date_span(bars: pl.DataFrame) -> tuple[date, date]:
    d = bars.get_column("date")
    lo, hi = d.min(), d.max()
    if not isinstance(lo, date) or not isinstance(hi, date):
        raise ValueError("bars without dates")
    return lo, hi


# --- building it from the database --------------------------------------------------------


async def universe(
    db: AsyncSession, spec: ResearchSpec
) -> tuple[list[Security], dict[int, Membership]]:
    slugs = ["sp500", "tsx60"] if spec.universe == "both" else [spec.universe]
    bench = {(s, m.value) for s, m in benchmark_ids()}
    secs: dict[int, Security] = {}
    membership: dict[int, Membership] = {}
    for slug in slugs:
        rows = (
            await db.execute(
                select(Security, UniverseMember.valid_from, UniverseMember.valid_to)
                .join(UniverseMember, UniverseMember.security_id == Security.id)
                .join(UniverseList, UniverseList.id == UniverseMember.list_id)
                .where(UniverseList.slug == slug)
            )
        ).all()
        for sec, a, b in rows:
            if (sec.symbol, sec.market) in bench:
                continue
            secs[sec.id] = sec
            if PIT_MEMBERSHIP.get(slug):
                membership[sec.id] = [*(membership.get(sec.id) or []), (a, b)]
            else:
                membership[sec.id] = None
    return list(secs.values()), membership


@dataclass
class _Shared:
    benchmarks: dict[str, pl.DataFrame]
    fx_frame: pl.DataFrame
    fx_obs: list[FxObs]
    days: dict[str, list[date]]
    config: ModelConfig


_SHARED: _Shared | None = None


def _pool_init(shared: _Shared) -> None:
    """A pool worker: lower priority (see resources.background_priority), then the data."""
    background_priority()
    _init(shared)


def _init(shared: _Shared) -> None:
    global _SHARED
    _SHARED = shared


def _one(job: tuple[SecurityInputs, Membership]) -> pl.DataFrame | None:
    """One stock's rows as a frame (much smaller than a list of dicts when sent back)."""
    s = _SHARED
    if s is None:
        raise RuntimeError("worker not initialised")
    inp, membership = job
    m = inp.ref.market
    rows = security_rows(
        inp, s.benchmarks.get(m), s.fx_frame, s.fx_obs, s.days.get(m, []), s.config, membership
    )
    return pl.from_dicts(rows, infer_schema_length=None) if rows else None


def _executor(shared: _Shared, workers: int) -> Executor | None:
    if workers <= 1:
        _init(shared)
        return None
    return ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_pool_init,
        initargs=(shared,),
    )


async def build_dataset(
    db: AsyncSession,
    spec: ResearchSpec,
    config: ModelConfig,
    progress: Callable[[float, str], Awaitable[None]] | None = None,
    workers: int | None = None,
) -> pl.DataFrame:
    secs, membership = await universe(db, spec)
    if not secs:
        raise ResearchError("No stocks in that universe yet.")
    bench_bars = await load_benchmarks(db)
    spans = [date_span(b) for b in bench_bars.values()]
    if not spans:
        raise ResearchError("No benchmark prices yet: run the price job first.")
    # a year of warm-up: 52-week and 200-day signals need it
    start = spec.start or min(a for a, _ in spans) + timedelta(days=400)
    last = max(b for _, b in spans)
    end = min(spec.end, last) if spec.end else last
    days = {m: sample_days(m, start, end, spec.step) for m in {s.market for s in secs}}
    fx_frame = await load_fx(db)
    fx_obs = await load_fx_obs(
        db, start - timedelta(days=400), datetime.combine(end, time(23), TORONTO)
    )
    shared = _Shared(bench_bars, fx_frame, fx_obs, days, config)
    workers = get_settings().backtest_workers if workers is None else workers
    ex = _executor(shared, workers)
    loop = asyncio.get_running_loop()
    frames: list[pl.DataFrame] = []
    try:
        for i in range(0, len(secs), BATCH):
            chunk = secs[i : i + BATCH]
            inputs = await load_inputs(db, chunk, start, end)
            jobs = [(inp, membership.get(inp.ref.id)) for inp in inputs]
            if ex is None:
                parts = []
                for j in jobs:
                    parts.append(_one(j))
                    await asyncio.sleep(0)
            else:
                parts = await asyncio.gather(*[loop.run_in_executor(ex, _one, j) for j in jobs])
            frames += [f for f in parts if f is not None]
            if progress:
                done = min(i + BATCH, len(secs))
                await progress(0.02 + 0.6 * done / len(secs), f"Dataset: {done}/{len(secs)} stocks")
    finally:
        if ex is not None:
            ex.shutdown(cancel_futures=True)
    if not frames:
        raise ResearchError("None of these stocks has prices in that period.")
    frame = pl.concat(frames, how="diagonal_relaxed")
    benches = [benchmark_frame(m, b) for m, b in bench_bars.items()]
    return finish(frame, benches)


__all__ = ["CAT", "CATEGORIES", "RAW", "SIG", "build_dataset", "finish", "security_rows"]
