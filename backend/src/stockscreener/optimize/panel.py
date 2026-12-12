"""Per-stock scoring passes, run in worker processes like the backtester.

Pass 1: on sample days, every weighting candidate's composite (and the forward return).
Pass 2: every session, the chosen weighting (with permissive cutoffs) and the current model.
Both rebuild the causal history once per stock and score with the unchanged `score()`.
"""

import asyncio
import multiprocessing
from collections.abc import Awaitable, Callable, Iterable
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
    signal_obs,
)
from stockscreener.backtest.service import Membership, load_inputs
from stockscreener.db.models import Security
from stockscreener.markets import session_close_utc, sessions
from stockscreener.optimize.fast import Layout, capture, variant_col
from stockscreener.research.dataset import forward_returns, fwd_col, in_membership
from stockscreener.resources import background_priority
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.data import lookbacks
from stockscreener.scoring.engine import readings, score
from stockscreener.scoring.pit import FxObs, PitData
from stockscreener.technicals.settings import TechnicalSettings
from stockscreener.technicals.signals import signal_frame

BATCH = 25
SIG = "sig:"  # (optimize.ml reads these back, rounded to the stored 4 decimals)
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
    # A3: also record every signal's reading (`sig:` columns) for training a model
    features: bool = False


def sample_rows(inp: SecurityInputs, membership: Membership, s: Shared) -> pl.DataFrame | None:
    ref = inp.ref
    days = s.sample.get(ref.market, [])
    if not days:
        return None
    prices = price_series(inp.bars)
    pits = _pits(inp, s, s.configs.values())
    pit = pits[s.base.technicals]
    variants = _variant_pits(inp, s) if s.capture is not None else []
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
            v = view if cfg.technicals == s.base.technicals else pits[cfg.technicals].view(as_of)
            row[f"c:{key}"] = score(ref, as_of, v, cfg).composite
        if s.features:
            values, _ = readings(ref, as_of, view, s.base)
            row.update({SIG + k: x for k, x in values.items()})
        if s.capture is not None and s.check is not None:
            row.update(capture(view, s.base, s.capture))
            row[CHECK_COL] = score(ref, as_of, view, s.check).composite
            for vpit, types, suffix in variants:
                row.update(capture(vpit.view(as_of), s.base, s.capture, types, suffix))
        rows.append(row)
    if not rows:
        return None
    df = pl.from_dicts(rows, infer_schema_length=None)
    floats = [c for c in df.columns if c.startswith(("r:", "e:", SIG))]
    return df.with_columns(pl.col(floats).cast(pl.Float32)) if floats else df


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
    pits = _pits(inp, s, s.configs.values())
    return (
        ref.id,
        prices,
        {
            k: _slim(score_series(ref, pits[cfg.technicals], days, cfg))
            for k, cfg in s.configs.items()
        },
    )


def _pits(
    inp: SecurityInputs, s: Shared, configs: Iterable[ModelConfig]
) -> dict[TechnicalSettings, PitData]:
    """One rebuilt history per distinct set of indicator settings (R10b)."""
    out: dict[TechnicalSettings, PitData] = {}
    for st in [s.base.technicals, *(c.technicals for c in configs)]:
        if st not in out:
            cfg = s.base.model_copy(update={"technicals": st})
            out[st], _ = build_pit(
                inp, s.benchmarks.get(inp.ref.market), s.fx_frame, s.fx_obs, s.start, s.end, cfg
            )
    return out


def _variant_pits(inp: SecurityInputs, s: Shared) -> list[tuple[PitData, frozenset[str], str]]:
    """For the deep search's indicator options: the technical signals each option changes,
    recomputed with it, as a point-in-time history of their own."""
    if s.capture is None or not s.capture.indicators:
        return []
    ref = inp.ref
    cont_back, event_back = lookbacks([s.base])
    since = s.start - max(cont_back, event_back)
    out = []
    for knob, i, settings in s.capture.variants(s.base.technicals):
        frame = signal_frame(inp.bars, s.benchmarks.get(ref.market), settings).filter(
            pl.col("signal_type").is_in(list(knob.types))
        )
        pit = PitData(ref, signals=signal_obs(frame, ref.market, since, s.end))
        out.append((pit, frozenset(knob.types), variant_col("", knob.key, i)))
    return out


_SHARED: Shared | None = None
_MODE = "sample"


def _pool_init(shared: Shared, mode: str) -> None:
    """A pool worker: lower priority (see resources.background_priority), then the data."""
    background_priority()
    _init(shared, mode)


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
        initializer=_pool_init,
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
