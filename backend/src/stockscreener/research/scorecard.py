"""Signal scorecard (docs/MODEL_OPTIMIZATION.md §5): how well each signal, on its own,
ranked stocks by what they returned next.

Everything here is measured on the *design* period only, except the validation check at
the end (one look per run). Rows outside the index on that day are left out.
"""

from dataclasses import dataclass
from typing import Any

import polars as pl

from stockscreener.research.config import HORIZONS, Splits
from stockscreener.research.dataset import CAT, RAW, SIG, fwd_col, signal_columns
from stockscreener.research.stats import (
    KEYS,
    ic_series,
    monotonic,
    pct_rank,
    quintiles,
    summarize_ic,
    turnover,
)
from stockscreener.scoring.catalog import catalog_by_type, is_event_type

# Groups with a documented reason to work (academic evidence): weaker evidence is enough
DOCUMENTED = {"relative", "momentum", "valuation", "quality", "earnings", "insiders", "growth"}
T_STRONG, T_DOCUMENTED = 3.0, 2.0
MIN_COVERAGE = 0.05  # signals with readings on fewer rows than this are not judged
MIN_EVENT_COVERAGE = 0.003  # events are rare by nature


def min_coverage(col: str) -> float:
    return MIN_EVENT_COVERAGE if is_event_type(col.removeprefix(SIG)) else MIN_COVERAGE


MIN_DATES = 20


@dataclass(frozen=True)
class Verdict:
    action: str  # keep | flip | drop | no data
    reason: str


def with_period(df: pl.DataFrame, splits: Splits) -> pl.DataFrame:
    """Adds `period` (design / validation / holdout / gap) and keeps index members only."""
    dates = df.get_column("date").unique()
    lookup = pl.DataFrame(
        {"date": dates, "period": [splits.period(d) for d in dates.to_list()]},
        schema={"date": pl.Date, "period": pl.Utf8},
    )
    out = df.join(lookup, on="date", how="left")
    if "in_universe" in out.columns:
        out = out.filter(pl.col("in_universe"))
    return out


def part(df: pl.DataFrame, period: str) -> pl.DataFrame:
    return df.filter(pl.col("period") == period)


def judge(
    group: str | None,
    ic: dict[str, Any],
    by_market: dict[str, dict[str, Any]],
    coverage: float,
    need_coverage: float = MIN_COVERAGE,
) -> Verdict:
    t, mean = ic.get("t"), ic.get("ic")
    if coverage < need_coverage or t is None or mean is None or ic.get("dates", 0) < MIN_DATES:
        return Verdict("no data", "too few readings to judge")
    signs = [
        1 if m["ic"] > 0 else -1
        for m in by_market.values()
        if m.get("ic") is not None and m.get("dates", 0) >= MIN_DATES and abs(m.get("t") or 0) > 1
    ]
    if len(set(signs)) > 1:
        return Verdict("drop", "works in opposite directions in the US and Canada")
    need = T_DOCUMENTED if group in DOCUMENTED else T_STRONG
    if abs(t) <= need:
        return Verdict("drop", f"|t| {abs(t):.1f} is below {need:.0f}: could be luck")
    if mean > 0:
        return Verdict("keep", f"higher readings were followed by better returns (t {t:.1f})")
    return Verdict("flip", f"works backwards: higher readings were followed by worse (t {t:.1f})")


def regime_ics(df: pl.DataFrame, col: str, target: str, h: int, step: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for flag, labels in (
        ("bench_above_200", ("market_up", "market_down")),
        ("bench_vol_high", ("calm", "volatile")),
    ):
        if flag not in df.columns:
            continue
        for value, label in zip((True, False), labels, strict=True):
            if flag == "bench_vol_high":
                value = not value  # calm = volatility not high
            sub = df.filter(pl.col(flag) == value)
            out[label] = summarize_ic(ic_series(sub, col, target), h, step).get("ic")
    return out


def by_year(df: pl.DataFrame, col: str, target: str) -> dict[str, float]:
    ics = ic_series(df, col, target)
    if ics.is_empty():
        return {}
    y = ics.group_by(pl.col("date").dt.year().alias("y")).agg(pl.col("ic").mean()).sort("y")
    return {str(a): round(b, 3) for a, b in zip(y["y"].to_list(), y["ic"].to_list(), strict=True)}


def sector_neutral(df: pl.DataFrame, col: str, h: int, step: int) -> float | None:
    """IC of the signal ranked within its sector against the sector-relative return."""
    target = fwd_col(h, "_xs")
    if target not in df.columns:
        return None
    sub = df.select(*KEYS, "sector", col, target).drop_nulls()
    if sub.is_empty():
        return None
    sub = sub.with_columns(pct_rank(col, (*KEYS, "sector")).alias("_sr"))
    return summarize_ic(ic_series(sub, "_sr", target), h, step).get("ic")


def study(
    df: pl.DataFrame, col: str, h: int, step: int, group: str | None, detail: bool = True
) -> dict[str, Any]:
    """Every number for one column on the design period."""
    target = fwd_col(h)
    total = df.height or 1
    readings = df.filter(pl.col(col).is_not_null() & (pl.col(col) != 0)).height
    coverage = readings / total
    ic = summarize_ic(ic_series(df, col, target), h, step)
    markets: dict[str, dict[str, Any]] = {}
    for m in df.get_column("market").unique().sort().to_list():
        markets[m] = summarize_ic(ic_series(df.filter(pl.col("market") == m), col, target), h, step)
    verdict = judge(group, ic, markets, coverage, min_coverage(col))
    row: dict[str, Any] = {"coverage": round(coverage, 3), **ic, "markets": markets}
    row["verdict"], row["why"] = verdict.action, verdict.reason
    if not detail or verdict.action == "no data":
        return row
    row["decay"] = {
        str(k): summarize_ic(ic_series(df, col, fwd_col(k)), k, step).get("ic")
        for k in HORIZONS
        if fwd_col(k) in df.columns
    }
    q = quintiles(df, col, target)
    row["quintiles"] = q
    row["monotonic"] = monotonic(q)
    row["sector_neutral_ic"] = sector_neutral(df, col, h, step)
    raw = RAW + col.removeprefix(SIG)
    if raw in df.columns:
        # the underlying value (e.g. the RSI itself): if it ranks better than the model's
        # -1..+1 reading, the conversion to a reading is losing information
        row["raw_ic"] = summarize_ic(ic_series(df, raw, target), h, step).get("ic")
    row["turnover"] = turnover(df, col)
    row["regimes"] = regime_ics(df, col, target, h, step)
    row["years"] = by_year(df, col, target)
    return row


def validation_check(
    df: pl.DataFrame, col: str, h: int, step: int, design_ic: float | None
) -> dict[str, Any]:
    v = summarize_ic(ic_series(df, col, fwd_col(h)), h, step)
    same = None
    if v.get("ic") is not None and design_ic is not None and (v.get("dates") or 0) >= 5:
        same = (v["ic"] > 0) == (design_ic > 0)  # type: ignore[operator]
    return {"ic": v.get("ic"), "t": v.get("t"), "dates": v.get("dates"), "same_sign": same}


def scorecard(df: pl.DataFrame, splits: Splits, h: int, step: int) -> dict[str, Any]:
    """df: the dataset with `period` (see with_period)."""
    design, valid = part(df, "design"), part(df, "validation")
    catalog = catalog_by_type()
    signals: dict[str, Any] = {}
    for col in signal_columns(df):
        key = col[len(SIG) :]
        entry = catalog.get(key)
        row = study(design, col, h, step, entry.group if entry else None)
        row["group"] = entry.group if entry else None
        row["category"] = entry.category if entry else None
        row["kind"] = entry.kind if entry else None
        if row["verdict"] != "no data" and not valid.is_empty():
            row["validation"] = validation_check(valid, col, h, step, row.get("ic"))
        signals[key] = row
    model: dict[str, Any] = {}
    for col in ["composite", *[c for c in df.columns if c.startswith(CAT)]]:
        row = study(design, col, h, step, None)
        row.pop("verdict", None)
        row.pop("why", None)
        if not valid.is_empty():
            row["validation"] = validation_check(valid, col, h, step, row.get("ic"))
        model[col] = row
    judged = [s for s in signals.values() if s["verdict"] != "no data"]
    return {
        "horizon": h,
        "signals": signals,
        "model": model,
        "tested": len(judged),
        # with this many tries, about 1 in 20 clears |t| > 2 by pure chance
        "expected_lucky": round(0.05 * len(judged), 1),
        "counts": {
            a: sum(1 for s in signals.values() if s["verdict"] == a)
            for a in ("keep", "flip", "drop", "no data")
        },
    }


def kept(card: dict[str, Any]) -> dict[str, int]:
    """signal column -> +1 (keep) or -1 (flip)."""
    return {
        SIG + k: (1 if v["verdict"] == "keep" else -1)
        for k, v in card["signals"].items()
        if v["verdict"] in ("keep", "flip")
    }
