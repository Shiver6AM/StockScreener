"""Per-stock scoring passes, run in worker processes like the backtester.

Pass 1: on sample days, every weighting candidate's composite (and the forward return).
Pass 2: every session, the chosen weighting (with permissive cutoffs) and the current model.
Both rebuild the causal history once per stock and score with the unchanged `score()`.
"""

import asyncio
import multiprocessing
from collections.abc import Awaitable, Callable
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
import polars as pl
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.history import (
    PriceSeries,
    ScoreSeries,
    SecurityInputs,
    build_pit,
    price_series,
    score_series,
)
from stockscreener.backtest.service import Membership, load_inputs
from stockscreener.db.models import Security
from stockscreener.markets import session_close_utc, sessions
from stockscreener.optimize.fast import Layout, capture
from stockscreener.research.dataset import forward_returns, fwd_col, in_membership
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.engine import score
from stockscreener.scoring.pit import FxObs

BATCH = 25
CHECK_COL = "c:_fast_check"


@dataclass
class Shared:
    benchmarks: dict[str, pl.DataFrame]
    fx_frame: pl.DataFrame
    fx_obs: list[FxObs]
    start: date
    end: date
    sample: dict[str, list[date]]  # market -> sample days
    horizon: int
    configs: dict[str, ModelConfig]  # pass 1: candidates; pass 2: "model" and "current"
    base: ModelConfig  # sets how far back the history is rebuilt
    # deep search (R10a): capture every reading, and score `check` with score() to verify
    # the fast re-scoring against it
    capture: Layout | None = None
    check: ModelConfig | None = None


def sample_rows(inp: SecurityInputs, membership: Membership, s: Shared) -> pl.DataFrame | None:
    ref = inp.ref
    days = s.sample.get(ref.market, [])
    if not days:
        return None
    prices = price_series(inp.bars)
    pit, _ = build_pit(
        inp, s.benchmarks.get(ref.market), s.fx_frame, s.fx_obs, s.start, s.end, s.base
    )
    rows: list[dict[str, Any]] = []
    target = fwd_col(s.horizon)
    for d in days:
        i = prices.index.get(d)
        if i is None:
            continue
        as_of = session_close_utc(ref.market, d)
        view = pit.view(as_of)
        row: dict[str, Any] = {
            "date": d,
            "security_id": ref.id,
            "market": ref.market,
            "in_universe": in_membership(membership, d),
            target: forward_returns(prices, i, (s.horizon,))[target],
        }
        for key, cfg in s.configs.items():
            row[f"c:{key}"] = score(ref, as_of, view, cfg).composite
        if s.capture is not None and s.check is not None:
            row.update(capture(view, s.base, s.capture))
            row[CHECK_COL] = score(ref, as_of, view, s.check).composite
        rows.append(row)
    if not rows:
        return None
    df = pl.from_dicts(rows, infer_schema_length=None)
    readings = [c for c in df.columns if c.startswith(("r:", "e:"))]
    return df.with_columns(pl.col(readings).cast(pl.Float32)) if readings else df


def _slim(series: ScoreSeries) -> ScoreSeries:
    """The simulation doesn't use per-group points: drop them to save memory."""
    n = len(series.dates)
    return ScoreSeries(
        series.dates,
        series.composite,
        series.confidence,
        series.ratings,
        series.cat_score,
        np.empty((n, 0), dtype=np.float32),
        series.top_group,
    )


def daily_series(
    inp: SecurityInputs, membership: Membership, s: Shared
) -> tuple[int, PriceSeries, dict[str, ScoreSeries]] | None:
    ref = inp.ref
    prices = price_series(inp.bars)
    days = [d for d in sessions(ref.market, s.start, s.end) if d in prices.index]
    if not days:
        return None
    pit, _ = build_pit(
        inp, s.benchmarks.get(ref.market), s.fx_frame, s.fx_obs, s.start, s.end, s.base
    )
    return (
        ref.id,
        prices,
        {k: _slim(score_series(ref, pit, days, cfg)) for k, cfg in s.configs.items()},
    )


_SHARED: Shared | None = None
_MODE = "sample"


def _init(shared: Shared, mode: str) -> None:
    global _SHARED, _MODE
    _SHARED, _MODE = shared, mode


def _one(job: tuple[SecurityInputs, Membership]) -> Any:
    if _SHARED is None:
        raise RuntimeError("worker not initialised")
    inp, membership = job
    if _MODE == "sample":
        return sample_rows(inp, membership, _SHARED)
    return daily_series(inp, membership, _SHARED)


def _executor(shared: Shared, mode: str, workers: int) -> Executor | None:
    if workers <= 1:
        _init(shared, mode)
        return None
    return ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init,
        initargs=(shared, mode),
    )


async def run_pass(
    db: AsyncSession,
    secs: list[Security],
    membership: dict[int, Membership],
    shared: Shared,
    mode: str,
    workers: int,
    progress: Callable[[float, str], Awaitable[None]],
    lo: float,
    hi: float,
    label: str,
) -> list[Any]:
    ex = _executor(shared, mode, workers)
    loop = asyncio.get_running_loop()
    out: list[Any] = []
    try:
        for i in range(0, len(secs), BATCH):
            chunk = secs[i : i + BATCH]
            inputs = await load_inputs(db, chunk, shared.start, shared.end)
            jobs = [(inp, membership.get(inp.ref.id)) for inp in inputs]
            if ex is None:
                for j in jobs:
                    out.append(_one(j))
                    await asyncio.sleep(0)
            else:
                out += await asyncio.gather(*[loop.run_in_executor(ex, _one, j) for j in jobs])
            done = min(i + BATCH, len(secs))
            await progress(lo + (hi - lo) * done / len(secs), f"{label}: {done}/{len(secs)} stocks")
    finally:
        if ex is not None:
            ex.shutdown(cancel_futures=True)
    return [o for o in out if o is not None]
