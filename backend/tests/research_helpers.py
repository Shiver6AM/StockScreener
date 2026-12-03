"""A synthetic research dataset with planted signals (no database, no price history):

- `sig:momentum.rsi14` predicts returns (keep), `sig:trend.macd_hist` predicts them
  backwards (flip), `sig:volume.obv_trend` is noise (drop);
- `sig:range.pos52w` only works when `sig:relative.rs63` is high (an interaction).
"""

from datetime import date, timedelta

import numpy as np
import polars as pl

from stockscreener.research.config import HORIZONS
from stockscreener.research.dataset import fwd_col

GOOD, BACK, NOISE = "sig:momentum.rsi14", "sig:trend.macd_hist", "sig:volume.obv_trend"
INTER_A, INTER_B = "sig:range.pos52w", "sig:relative.rs63"


def synthetic(
    n_stocks: int = 60, start: int = 2008, end: int = 2025, step_days: int = 7, seed: int = 1
) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    days: list[date] = []
    d = date(start, 1, 2)
    while d.year <= end:
        days.append(d)
        d += timedelta(days=step_days)
    n = len(days) * n_stocks
    good = rng.uniform(-1, 1, n)
    back = rng.uniform(-1, 1, n)
    noise = rng.uniform(-1, 1, n)
    a = rng.uniform(-1, 1, n)
    b = rng.uniform(-1, 1, n)
    base = 0.02 * good - 0.015 * back + 0.03 * a * (b > 0)
    markets = np.array(["US" if i % 4 else "TSX" for i in range(n_stocks)] * len(days))
    out: dict[str, object] = {
        "date": np.repeat(np.array(days, dtype="datetime64[D]"), n_stocks),
        "security_id": np.tile(np.arange(1, n_stocks + 1), len(days)),
        "symbol": [f"S{i}" for i in np.tile(np.arange(1, n_stocks + 1), len(days))],
        "market": markets,
        "sector": np.tile(
            np.array(["Tech", "Energy", "Banks"])[np.arange(n_stocks) % 3], len(days)
        ),
        "in_universe": np.ones(n, dtype=bool),
        GOOD: good,
        BACK: back,
        NOISE: noise,
        INTER_A: a,
        INTER_B: b,
        "sig:event.golden_cross": np.where(rng.random(n) < 0.03, 1.0, 0.0),
        "composite": 0.5 * good + 0.5 * noise,
        "cat:technical": 0.5 * good + 0.5 * noise,
        "bench_above_200": np.tile(rng.random(len(days)) > 0.3, 1).repeat(n_stocks),
        "bench_vol_high": np.tile(rng.random(len(days)) > 0.5, 1).repeat(n_stocks),
        "vol63": rng.uniform(0.1, 0.6, n),
        "adv_usd": rng.uniform(1e6, 1e9, n),
    }
    for h in HORIZONS:
        scale = (h / 21) ** 0.5
        r = base * scale + rng.normal(0, 0.08 * scale, n)
        out[fwd_col(h)] = r
        out[fwd_col(h, "_xb")] = r
        out[fwd_col(h, "_xs")] = r
    df = pl.DataFrame(out)
    return df.with_columns(pl.col("date").cast(pl.Date))
