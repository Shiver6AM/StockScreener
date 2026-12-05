"""Point-in-time fundamental metrics.

1. `snapshots()` replays facts in publication order and records what was known after each
   publication: trailing-twelve-month (TTM) sums, prior-year TTM, latest balance sheet.
2. `daily_metrics()` attaches the latest snapshot available at each session's close to the
   daily prices (converting currencies with point-in-time USD/CAD rates) and computes
   valuation ratios.
3. `own_history_percentile()` ranks a value against the security's own past (causal).
"""

import bisect
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.fundamentals.facts import Fact

SNAPSHOT_FIELDS = [
    "period_end",
    "basis",
    "currency",
    "revenue_ttm",
    "revenue_prev_ttm",
    "gross_profit_ttm",
    "operating_income_ttm",
    "net_income_ttm",
    "net_income_prev_ttm",
    "revenue_q",
    "revenue_q_prev",
    "net_income_q",
    "net_income_q_prev",
    "eps_ttm",
    "ocf_ttm",
    "capex_ttm",
    "depreciation_ttm",
    "shares",
    "equity",
    "equity_prev",
    "total_assets",
    "total_liabilities",
    "cash",
    "debt",
]


@dataclass
class _State:
    # (metric, period_type) -> {period_end: (value, unit, period_start)}
    data: dict[tuple[str, str], dict[date, tuple[float, str]]] = field(default_factory=dict)

    def put(self, f: Fact) -> None:
        self.data.setdefault((f.metric, f.period_type), {})[f.period_end] = (f.value, f.unit)

    def series(self, metric: str, ptype: str) -> list[tuple[date, float]]:
        d = self.data.get((metric, ptype), {})
        return sorted(((k, v[0]) for k, v in d.items()), reverse=True)

    def unit(self, metric: str) -> str | None:
        for ptype in ("Q", "FY", "I"):
            d = self.data.get((metric, ptype))
            if d:
                return d[max(d)][1]
        return None


def _consecutive(quarters: list[tuple[date, float]], end: date) -> list[float] | None:
    """Four quarters ending at `end`, each ~3 months apart."""
    ends = {e: v for e, v in quarters}
    out = []
    cur = end
    for _ in range(4):
        match = next((e for e in ends if abs((e - cur).days) <= 12), None)
        if match is None:
            return None
        out.append(ends[match])
        cur = match - timedelta(days=91)
    return out


def _ttm(
    state: _State, metric: str, anchor: date | None = None
) -> tuple[float | None, str, date | None]:
    """TTM value ending at the latest quarter (or at `anchor`, ~a year earlier)."""
    q = state.series(metric, "Q")
    fy = state.series(metric, "FY")
    if q:
        end = (
            q[0][0]
            if anchor is None
            else next((e for e, _ in q if abs((e - anchor).days) <= 20), None)
        )
        if end is not None:
            vals = _consecutive(q, end)
            if vals is not None:
                return sum(vals), "TTM", end
    if fy:
        if anchor is None:
            latest_q = q[0][0] if q else None
            end, val = fy[0]
            if latest_q is None or end >= latest_q - timedelta(days=100):
                return val, "FY", end
        else:
            m = next(((e, v) for e, v in fy if abs((e - anchor).days) <= 20), None)
            if m:
                return m[1], "FY", m[0]
    return None, "", None


def _latest_instant(state: _State, metric: str, near: date | None = None) -> float | None:
    s = state.series(metric, "I")
    if not s:
        return None
    if near is None:
        return s[0][1]
    m = next((v for e, v in s if abs((e - near).days) <= 45), None)
    return m


def _quarter_yoy(state: _State, metric: str, prefix: str) -> dict[str, float | None]:
    """Latest quarter and the same quarter a year earlier (growth fallback when there isn't
    enough history for a full trailing-twelve-month comparison)."""
    q = state.series(metric, "Q")
    if not q:
        return {prefix: None, f"{prefix}_prev": None}
    end, val = q[0]
    prev = next((v for e, v in q if abs((e - (end - timedelta(days=365))).days) <= 20), None)
    return {prefix: val, f"{prefix}_prev": prev}


def is_financial(sector: str | None) -> bool:
    """Banks/insurers: cash-flow, debt and EBITDA ratios don't mean what they do elsewhere."""
    s = (sector or "").lower()
    return "financ" in s or "bank" in s or "insurance" in s


def blank_for_financials(df: pl.DataFrame, sector: str | None) -> pl.DataFrame:
    if not is_financial(sector):
        return df
    cols = [
        c
        for c in (
            "fcf_ttm",
            "fcf_yield",
            "debt_to_equity",
            "ev_ebitda",
            "enterprise_value",
            "gross_profitability",  # banks and insurers have no meaningful gross profit
        )
        if c in df.columns
    ]
    return df.with_columns([pl.lit(None, dtype=pl.Float64).alias(c) for c in cols])


def _snapshot(state: _State) -> dict[str, Any] | None:
    rev, basis, end = _ttm(state, "revenue")
    ni, ni_basis, ni_end = _ttm(state, "net_income")
    if end is None and ni_end is None:
        return None
    period_end = end or ni_end
    if period_end is None:
        return None
    prev_anchor = period_end - timedelta(days=365)
    shares_q = state.series("diluted_shares", "Q")
    shares = shares_q[0][1] if shares_q else _latest_instant(state, "shares_outstanding")
    if shares is None:
        fy_sh = state.series("diluted_shares", "FY")
        shares = fy_sh[0][1] if fy_sh else None
    lt = _latest_instant(state, "long_term_debt")
    st = _latest_instant(state, "short_term_debt")
    debt = None if lt is None and st is None else (lt or 0.0) + (st or 0.0)
    eps_q = state.series("eps_diluted", "Q")
    eps_vals = _consecutive(eps_q, eps_q[0][0]) if eps_q else None
    eps_ttm = sum(eps_vals) if eps_vals else (_ttm(state, "eps_diluted")[0])
    unit = state.unit("revenue") or state.unit("net_income") or "USD"
    return {
        "period_end": period_end,
        "basis": basis or ni_basis,
        "currency": unit,
        "revenue_ttm": rev,
        "revenue_prev_ttm": _ttm(state, "revenue", prev_anchor)[0],
        "gross_profit_ttm": _ttm(state, "gross_profit")[0],
        "operating_income_ttm": _ttm(state, "operating_income")[0],
        "net_income_ttm": ni,
        "net_income_prev_ttm": _ttm(state, "net_income", prev_anchor)[0],
        **_quarter_yoy(state, "revenue", "revenue_q"),
        **_quarter_yoy(state, "net_income", "net_income_q"),
        "eps_ttm": eps_ttm,
        "ocf_ttm": _ttm(state, "operating_cash_flow")[0],
        "capex_ttm": _ttm(state, "capex")[0],
        "depreciation_ttm": _ttm(state, "depreciation")[0],
        "shares": shares,
        "equity": _latest_instant(state, "equity"),
        "equity_prev": _latest_instant(state, "equity", prev_anchor),
        "total_assets": _latest_instant(state, "total_assets"),
        "total_liabilities": _latest_instant(state, "total_liabilities"),
        "cash": _latest_instant(state, "cash"),
        "debt": debt,
    }


def snapshots(facts: list[Fact]) -> pl.DataFrame:
    """One row per publication time with everything known at that moment."""
    schema: dict[str, Any] = {"available_at": pl.Datetime("us", "UTC")}
    for f in SNAPSHOT_FIELDS:
        schema[f] = (
            pl.Date
            if f == "period_end"
            else pl.String
            if f in ("basis", "currency")
            else pl.Float64
        )
    if not facts:
        return pl.DataFrame(schema=schema)
    state = _State()
    rows = []
    ordered = sorted(facts, key=lambda f: f.available_at)
    i = 0
    while i < len(ordered):
        t = ordered[i].available_at
        while i < len(ordered) and ordered[i].available_at == t:
            state.put(ordered[i])
            i += 1
        snap = _snapshot(state)
        if snap is not None:
            rows.append({"available_at": t, **snap})
    if not rows:
        return pl.DataFrame(schema=schema)
    return pl.DataFrame(rows, schema=schema)


def _pos(e: pl.Expr) -> pl.Expr:
    return pl.when(e > 0).then(e)


def _safe_div(a: pl.Expr, b: pl.Expr) -> pl.Expr:
    return pl.when(b.is_not_null() & (b != 0)).then(a / b).otherwise(None)


def add_derived(df: pl.DataFrame) -> pl.DataFrame:
    """Price-free metrics (growth, margins, returns, leverage)."""
    avg_equity = (
        pl.when(pl.col("equity_prev").is_not_null())
        .then((pl.col("equity") + pl.col("equity_prev")) / 2)
        .otherwise(pl.col("equity"))
    )
    return df.with_columns(
        pl.coalesce(
            _safe_div(pl.col("revenue_ttm"), _pos(pl.col("revenue_prev_ttm"))) - 1,
            _safe_div(pl.col("revenue_q"), _pos(pl.col("revenue_q_prev"))) - 1,
        ).alias("revenue_growth"),
        pl.coalesce(
            _safe_div(pl.col("net_income_ttm"), _pos(pl.col("net_income_prev_ttm"))) - 1,
            _safe_div(pl.col("net_income_q"), _pos(pl.col("net_income_q_prev"))) - 1,
        ).alias("earnings_growth"),
        _safe_div(pl.col("gross_profit_ttm"), _pos(pl.col("revenue_ttm"))).alias("gross_margin"),
        _safe_div(pl.col("operating_income_ttm"), _pos(pl.col("revenue_ttm"))).alias(
            "operating_margin"
        ),
        _safe_div(pl.col("net_income_ttm"), _pos(pl.col("revenue_ttm"))).alias("net_margin"),
        # Novy-Marx (2013): gross profit / total assets
        _safe_div(pl.col("gross_profit_ttm"), _pos(pl.col("total_assets"))).alias(
            "gross_profitability"
        ),
        _safe_div(pl.col("net_income_ttm"), pl.when(avg_equity > 0).then(avg_equity)).alias("roe"),
        _safe_div(pl.col("debt"), _pos(pl.col("equity"))).alias("debt_to_equity"),
        (pl.col("ocf_ttm") - pl.col("capex_ttm").abs().fill_null(0)).alias("fcf_ttm"),
    )


def daily_metrics(
    bars: pl.DataFrame,
    snaps: pl.DataFrame,
    close_times: pl.DataFrame,
    price_currency: str,
    fx: pl.DataFrame | None,
) -> pl.DataFrame:
    """Daily valuation. `close_times`: date -> close_utc for each bar date.
    `fx`: date, rate (CAD per USD), used point-in-time to convert price to the reporting
    currency."""
    if snaps.is_empty() or bars.is_empty():
        return pl.DataFrame()
    snaps = add_derived(snaps).sort("available_at")
    daily = (
        bars.select("date", "close")
        .join(close_times, on="date", how="left")
        .sort("close_utc")
        .join_asof(snaps, left_on="close_utc", right_on="available_at", strategy="backward")
        .filter(pl.col("available_at").is_not_null())
        .sort("date")
    )
    if daily.is_empty():
        return daily
    if fx is not None and not fx.is_empty():
        daily = daily.join_asof(
            fx.select("date", pl.col("rate").alias("usdcad")).sort("date"),
            on="date",
            strategy="backward",
            # Bank of Canada publishes a day's rate at ~16:30, after the close: use the
            # previous day's rate (rule 3: point-in-time FX).
            allow_exact_matches=False,
        )
    else:
        daily = daily.with_columns(pl.lit(None, dtype=pl.Float64).alias("usdcad"))
    report_ccy = pl.col("currency").str.slice(0, 3)
    price_report = (
        pl.when(report_ccy == price_currency)
        .then(pl.col("close"))
        .when((price_currency == "CAD") & (report_ccy == "USD"))
        .then(pl.col("close") / pl.col("usdcad"))
        .when((price_currency == "USD") & (report_ccy == "CAD"))
        .then(pl.col("close") * pl.col("usdcad"))
        .otherwise(None)
    )
    daily = daily.with_columns(price_report.alias("price_report"))
    mcap = pl.col("price_report") * pl.col("shares")
    ebitda = pl.col("operating_income_ttm") + pl.col("depreciation_ttm").fill_null(0)
    daily = (
        daily.with_columns(mcap.alias("market_cap"))
        .with_columns(
            (
                pl.col("market_cap") + pl.col("debt").fill_null(0) - pl.col("cash").fill_null(0)
            ).alias("enterprise_value"),
        )
        .with_columns(
            _safe_div(pl.col("market_cap"), _pos(pl.col("net_income_ttm"))).alias("pe"),
            _safe_div(pl.col("market_cap"), _pos(pl.col("revenue_ttm"))).alias("ps"),
            _safe_div(pl.col("market_cap"), _pos(pl.col("equity"))).alias("pb"),
            _safe_div(pl.col("enterprise_value"), _pos(ebitda)).alias("ev_ebitda"),
            _safe_div(pl.col("fcf_ttm"), _pos(pl.col("market_cap"))).alias("fcf_yield"),
        )
    )
    # Discard implausible valuations (bad share counts, near-zero earnings)
    return daily.with_columns(
        pl.when(pl.col("pe") < 1000).then(pl.col("pe")).alias("pe"),
        pl.when(pl.col("ps") < 200).then(pl.col("ps")).alias("ps"),
        pl.when(pl.col("ev_ebitda") < 500).then(pl.col("ev_ebitda")).alias("ev_ebitda"),
    )


def own_history_percentile(
    values: list[float | None], window: int = 1260, min_history: int = 504
) -> list[float | None]:
    """Percentile (0..1) of each value among the previous `window` values (causal)."""
    out: list[float | None] = []
    hist: list[float] = []
    sorted_hist: list[float] = []
    for v in values:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            out.append(None)
            continue
        if len(sorted_hist) >= min_history:
            out.append(bisect.bisect_left(sorted_hist, v) / len(sorted_hist))
        else:
            out.append(None)
        hist.append(v)
        bisect.insort(sorted_hist, v)
        if len(hist) > window:
            old = hist.pop(0)
            del sorted_hist[bisect.bisect_left(sorted_hist, old)]
    return out


def latest_snapshot_at(snaps: pl.DataFrame, when: datetime) -> dict[str, Any] | None:
    view = snaps.filter(pl.col("available_at") <= when)
    if view.is_empty():
        return None
    return add_derived(view.tail(1)).row(0, named=True)
