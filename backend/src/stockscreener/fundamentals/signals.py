"""Fundamental, earnings and insider signals (score -1 bearish .. +1 bullish).

Scaling is deliberately simple and transparent; the Phase 4 model editor lets the user
re-weight or switch any of these off. Valuation is judged against the stock's own history
(sectors have very different "normal" P/E levels).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import polars as pl

from stockscreener.fundamentals.facts import Fact
from stockscreener.fundamentals.metrics import (
    blank_for_financials,
    daily_metrics,
    own_history_percentile,
    snapshots,
)
from stockscreener.markets import session_close_utc


@dataclass(frozen=True)
class FundSignalDef:
    key: str
    label: str
    value_col: str
    description: str


FUNDAMENTAL_SIGNALS: list[FundSignalDef] = [
    FundSignalDef(
        "fundamental.revenue_growth",
        "Revenue growth (TTM, YoY)",
        "revenue_growth",
        "+25% or more scores +1; shrinking revenue scores negative.",
    ),
    FundSignalDef(
        "fundamental.earnings_growth",
        "Earnings growth (TTM, YoY)",
        "earnings_growth",
        "+30% or more scores +1.",
    ),
    FundSignalDef(
        "fundamental.net_margin",
        "Net margin (TTM)",
        "net_margin",
        "20% or more scores +1; losses score negative.",
    ),
    FundSignalDef("fundamental.roe", "Return on equity", "roe", "25% or more scores +1."),
    FundSignalDef(
        "fundamental.debt_to_equity",
        "Debt to equity",
        "debt_to_equity",
        "No debt scores +1, 1.5x scores 0, 3x or more scores -1.",
    ),
    FundSignalDef(
        "fundamental.fcf_yield",
        "Free-cash-flow yield",
        "fcf_yield",
        "8% or more scores +1; negative free cash flow scores negative.",
    ),
    FundSignalDef(
        "fundamental.pe_vs_history",
        "P/E vs own 5-year history",
        "pe",
        "Cheapest in 5 years scores +1, most expensive -1 (needs 2+ years).",
    ),
    FundSignalDef(
        "fundamental.ps_vs_history",
        "P/S vs own 5-year history",
        "ps",
        "Cheapest in 5 years scores +1, most expensive -1 (needs 2+ years).",
    ),
    FundSignalDef(
        "fundamental.gross_profitability",
        "Gross profit on assets (TTM)",
        "gross_profitability",
        "Gross profit / total assets: 40% or more scores +1, 15% scores 0, -10% or less -1. "
        "Not used for banks and insurers.",
    ),
]
# Cross-sectional (needs every stock's valuation on the day): computed by
# ingestion/sector_signals.py, not by fundamental_signal_frame.
SECTOR_VALUE_SIGNAL = FundSignalDef(
    "fundamental.value_vs_sector",
    "Valuation vs sector peers",
    "value_rank",
    "Earnings and sales yield ranked against the same sector that day: cheapest +1, most "
    "expensive -1 (needs 5+ peers).",
)
INSIDER_SIGNAL = FundSignalDef(
    "insider.net_buying_90d",
    "Insider net buying (90 days)",
    "insider_net_ratio",
    "Open-market buys minus sales (excluding pre-planned 10b5-1 sales) as a share of "
    "market value; 0.05% of market value scores +/-1.",
)
OPPORTUNISTIC_SIGNAL = FundSignalDef(
    "insider.opportunistic_90d",
    "Insider net buying, routine traders left out (90 days)",
    "insider_opp_ratio",
    "Like insider net buying, but leaving out insiders who trade in the same month every "
    "year (routine trades say little; Cohen, Malloy & Pomorski 2012).",
)
INSIDER_SIGNALS = [INSIDER_SIGNAL, OPPORTUNISTIC_SIGNAL]
EVENT_LABELS = {
    "event.earnings_surprise": "Earnings surprise",
    "event.insider_cluster_buy": "Insider cluster buy",
}
FUND_SIGNAL_TYPES = [s.key for s in FUNDAMENTAL_SIGNALS] + [s.key for s in INSIDER_SIGNALS]

SIGNAL_SCHEMA = {
    "date": pl.Date(),
    "signal_type": pl.String(),
    "value": pl.Float64(),
    "score": pl.Float64(),
    "details": pl.String(),
}


def _clip(e: pl.Expr) -> pl.Expr:
    return e.clip(-1.0, 1.0)


def fundamental_signal_frame(daily: pl.DataFrame) -> pl.DataFrame:
    """Continuous fundamental signals from daily_metrics() output (+ insider ratio column)."""
    if daily.is_empty():
        return pl.DataFrame(schema=SIGNAL_SCHEMA)
    df = daily.sort("date")
    df = df.with_columns(
        pl.Series(
            "pe_pct", own_history_percentile(df.get_column("pe").to_list()), dtype=pl.Float64
        ),
        pl.Series(
            "ps_pct", own_history_percentile(df.get_column("ps").to_list()), dtype=pl.Float64
        ),
    )
    scores = {
        "fundamental.revenue_growth": _clip(pl.col("revenue_growth") / 0.25),
        "fundamental.earnings_growth": _clip(pl.col("earnings_growth") / 0.30),
        "fundamental.net_margin": _clip(pl.col("net_margin") / 0.20),
        "fundamental.roe": _clip(pl.col("roe") / 0.25),
        "fundamental.debt_to_equity": _clip((1.5 - pl.col("debt_to_equity")) / 1.5),
        "fundamental.fcf_yield": _clip(pl.col("fcf_yield") / 0.08),
        "fundamental.pe_vs_history": 1 - 2 * pl.col("pe_pct"),
        "fundamental.ps_vs_history": 1 - 2 * pl.col("ps_pct"),
        "fundamental.gross_profitability": _clip((pl.col("gross_profitability") - 0.15) / 0.25),
    }
    frames = []
    for s in FUNDAMENTAL_SIGNALS:
        frames.append(
            df.select(
                "date",
                pl.lit(s.key).alias("signal_type"),
                pl.col(s.value_col).cast(pl.Float64).alias("value"),
                scores[s.key].cast(pl.Float64).alias("score"),
                pl.lit(None, dtype=pl.String).alias("details"),
            )
            .drop_nulls(["score"])
            .filter(pl.col("score").is_finite())
        )
    for ins in INSIDER_SIGNALS:
        if ins.value_col in df.columns:
            frames.append(
                df.select(
                    "date",
                    pl.lit(ins.key).alias("signal_type"),
                    pl.col(ins.value_col).alias("value"),
                    _clip(pl.col(ins.value_col) / 0.0005).alias("score"),
                    pl.lit(None, dtype=pl.String).alias("details"),
                ).drop_nulls(["score"])
            )
    return pl.concat(frames).cast(SIGNAL_SCHEMA)  # type: ignore[arg-type]


ROUTINE_YEARS = 3


def mark_routine(trades: pl.DataFrame) -> pl.DataFrame:
    """Add `routine`: the insider also traded in the same calendar month in each of the
    previous three years (Cohen, Malloy & Pomorski 2012). Only trades already public when this
    one was count, so it's point in time. Insiders with less history aren't routine."""
    if trades.is_empty():
        return trades.with_columns(pl.lit(False).alias("routine"))
    rows = trades.select("insider_name", "transaction_date", "available_at").to_dicts()
    seen: dict[str, list[tuple[int, int, object]]] = {}
    for r in rows:
        seen.setdefault(r["insider_name"], []).append(
            (r["transaction_date"].year, r["transaction_date"].month, r["available_at"])
        )
    flags = []
    for r in rows:
        y, m, at = r["transaction_date"].year, r["transaction_date"].month, r["available_at"]
        past = {(py, pm) for py, pm, pat in seen[r["insider_name"]] if pat <= at}
        flags.append(all((y - k, m) in past for k in range(1, ROUTINE_YEARS + 1)))
    return trades.with_columns(pl.Series("routine", flags, dtype=pl.Boolean))


def insider_daily_ratio(
    trades: pl.DataFrame, daily: pl.DataFrame, window_days: int = 90
) -> pl.DataFrame:
    """Add `insider_net_ratio`: net open-market buying over the trailing window divided by
    market cap, and `insider_opp_ratio`: the same without routine traders' trades. Only trades
    already public by each day's close count (available_at)."""
    if daily.is_empty():
        return daily
    if trades.is_empty():
        return daily.with_columns(
            pl.lit(0.0).alias("insider_net_ratio"), pl.lit(0.0).alias("insider_opp_ratio")
        )
    t = (
        mark_routine(trades)
        .filter(
            pl.col("code").is_in(["P", "S"]) & ~(pl.col("planned_10b5_1") & (pl.col("code") == "S"))
        )
        .with_columns(
            (
                pl.col("shares")
                * pl.col("price").fill_null(0)
                * pl.when(pl.col("code") == "P").then(1).otherwise(-1)
            ).alias("signed_value")
        )
    )
    dates = daily.get_column("date").to_list()
    closes = daily.get_column("close_utc").to_list()
    rows = t.select("transaction_date", "available_at", "signed_value", "routine").to_dicts()
    ratios: list[float | None] = []
    opp: list[float | None] = []
    mcaps = daily.get_column("market_cap").to_list()
    for d, close, mcap in zip(dates, closes, mcaps, strict=True):
        start = d - timedelta(days=window_days)
        live = [
            r for r in rows if start < r["transaction_date"] <= d and r["available_at"] <= close
        ]
        net = sum(r["signed_value"] for r in live)
        net_opp = sum(r["signed_value"] for r in live if not r["routine"])
        ratios.append(net / mcap if mcap else None)
        opp.append(net_opp / mcap if mcap else None)
    return daily.with_columns(
        pl.Series("insider_net_ratio", ratios, dtype=pl.Float64),
        pl.Series("insider_opp_ratio", opp, dtype=pl.Float64),
    )


def cluster_buy_score(insiders: int) -> float:
    """Score of an insider cluster buy: +0.75 for two insiders, +1 for three or more."""
    return min(1.0, 0.5 + 0.25 * (insiders - 2) + 0.25)


def cluster_buy_events(
    trades: pl.DataFrame, window_days: int = 30, min_insiders: int = 2
) -> list[tuple[date, datetime, int]]:
    """Dates when at least `min_insiders` different insiders made open-market purchases
    within `window_days`. Returns (trade date that completed the cluster, when public, count).
    A new cluster can't start until the window after the previous one has passed."""
    if trades.is_empty():
        return []
    buys = (
        trades.filter((pl.col("code") == "P") & (pl.col("shares") > 0))
        .sort("available_at")
        .select("transaction_date", "available_at", "insider_name")
        .to_dicts()
    )
    events: list[tuple[date, datetime, int]] = []
    last_event: date | None = None
    for i, b in enumerate(buys):
        d = b["transaction_date"]
        if last_event and d <= last_event + timedelta(days=window_days):
            continue
        names = {
            x["insider_name"]
            for x in buys[: i + 1]
            if d - timedelta(days=window_days) < x["transaction_date"] <= d
        }
        if len(names) >= min_insiders:
            events.append((d, b["available_at"], len(names)))
            last_event = d
    return events


def daily_panel(
    facts: list[Fact],
    bars: pl.DataFrame,
    trades: pl.DataFrame,
    fx: pl.DataFrame | None,
    market: str,
    currency: str,
    sector: str | None,
) -> pl.DataFrame:
    """Daily fundamental/valuation panel (+ insider ratio) for one security. Point in time:
    each day sees only filings and insider trades public by its close, and the USD/CAD rate
    published before it (see tests/lookahead/test_signal_causality.py)."""
    if not facts or bars.is_empty():
        return pl.DataFrame()
    close_times = pl.DataFrame(
        {
            "date": bars.get_column("date"),
            "close_utc": [session_close_utc(market, d) for d in bars.get_column("date")],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC")},
    )
    daily = blank_for_financials(
        daily_metrics(bars, snapshots(facts), close_times, currency, fx), sector
    )
    if daily.is_empty():
        return daily
    return insider_daily_ratio(trades, daily)


def signal_label(signal_type: str) -> str:
    for s in [*FUNDAMENTAL_SIGNALS, *INSIDER_SIGNALS, SECTOR_VALUE_SIGNAL]:
        if s.key == signal_type:
            return s.label
    return EVENT_LABELS.get(signal_type, signal_type)
