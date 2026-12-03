"""Cross-sectional statistics on the research dataset (Polars)."""

import itertools
import math

import numpy as np
import polars as pl

from stockscreener.backtest.attribution import newey_west_t, overlap_lags

MIN_STOCKS = 8  # fewer stocks than this on a date: no IC that day
KEYS = ("date", "market")


def pct_rank(col: str, by: tuple[str, ...] = KEYS) -> pl.Expr:
    """Percentile rank 0..1 within each group (ties averaged); null stays null."""
    c = pl.col(col)
    n = c.count().over(*by)
    return (
        pl.when(c.is_null() | (n < 2))
        .then(None)
        .otherwise((c.rank("average").over(*by) - 1) / (n - 1))
    )


def ic_series(
    df: pl.DataFrame, signal: str, target: str, by: tuple[str, ...] = KEYS
) -> pl.DataFrame:
    """Spearman rank correlation between `signal` and `target` on each date (and market)."""
    sub = df.select(*by, signal, target).drop_nulls()
    if sub.is_empty():
        return pl.DataFrame(schema={**dict.fromkeys(by, pl.Date), "ic": pl.Float64, "n": pl.UInt32})
    out = (
        sub.group_by(*by)
        .agg(
            pl.corr(signal, target, method="spearman").alias("ic"),
            pl.len().alias("n"),
        )
        .filter((pl.col("n") >= MIN_STOCKS) & pl.col("ic").is_not_nan() & pl.col("ic").is_finite())
        .sort(*by)
    )
    return out


def summarize_ic(ics: pl.DataFrame, horizon: int, step: int) -> dict[str, float | int | None]:
    """Mean IC, overlap-corrected t-stat, share of positive dates."""
    if ics.is_empty():
        return {"ic": None, "t": None, "pos": None, "dates": 0}
    vals = ics.get_column("ic").to_numpy()
    t = newey_west_t(vals, overlap_lags(horizon, step))
    return {
        "ic": round(float(vals.mean()), 4),
        "t": round(t, 2) if t is not None and math.isfinite(t) else None,
        "pos": round(float((vals > 0).mean()), 3),
        "dates": int(vals.size),
    }


def paired_t(a: pl.DataFrame, b: pl.DataFrame, horizon: int, step: int) -> dict[str, float | None]:
    """Is IC series `a` reliably above `b`? (same dates; overlap-corrected)."""
    j = a.join(b, on=list(KEYS), suffix="_b").sort(*KEYS)
    if j.height < 3:
        return {"diff": None, "t": None}
    d = (j.get_column("ic") - j.get_column("ic_b")).to_numpy()
    t = newey_west_t(d, overlap_lags(horizon, step))
    return {
        "diff": round(float(d.mean()), 4),
        "t": round(t, 2) if t is not None and math.isfinite(t) else None,
    }


def quintiles(df: pl.DataFrame, signal: str, target: str) -> list[float | None]:
    """Average return (minus that date's average) of each fifth of stocks by the signal."""
    sub = df.select(*KEYS, signal, target).drop_nulls()
    if sub.is_empty():
        return [None] * 5
    sub = sub.with_columns(
        pct_rank(signal).alias("_r"),
        (pl.col(target) - pl.col(target).mean().over(*KEYS)).alias("_x"),
    ).drop_nulls("_r")
    sub = sub.with_columns((pl.col("_r") * 5).floor().clip(0, 4).cast(pl.Int8).alias("_q"))
    per_date = sub.group_by(*KEYS, "_q").agg(pl.col("_x").mean())
    q = per_date.group_by("_q").agg(pl.col("_x").mean()).sort("_q")
    got = dict(zip(q.get_column("_q").to_list(), q.get_column("_x").to_list(), strict=True))
    return [round(got[i], 5) if got.get(i) is not None else None for i in range(5)]


def monotonic(q: list[float | None]) -> bool | None:
    vals = [v for v in q if v is not None]
    if len(vals) < 5:
        return None
    up = all(b >= a for a, b in itertools.pairwise(vals))
    down = all(b <= a for a, b in itertools.pairwise(vals))
    return up or down


def turnover(df: pl.DataFrame, signal: str) -> float | None:
    """1 - correlation of each stock's rank with its rank one sample earlier (0 = static)."""
    sub = (
        df.select("security_id", *KEYS, signal)
        .drop_nulls()
        .with_columns(pct_rank(signal).alias("_r"))
        .sort("security_id", "date")
        .with_columns(pl.col("_r").shift(1).over("security_id").alias("_prev"))
        .drop_nulls(["_r", "_prev"])
    )
    if sub.height < 50:
        return None
    a, b = sub.get_column("_r").to_numpy(), sub.get_column("_prev").to_numpy()
    if a.std() == 0 or b.std() == 0:
        return None
    return round(1 - float(np.corrcoef(a, b)[0, 1]), 3)
