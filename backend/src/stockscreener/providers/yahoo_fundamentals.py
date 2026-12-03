"""Yahoo Finance fundamentals (via yfinance): earnings calendar/history for all stocks,
financial statements for companies that don't file with the SEC (most TSX-only issuers), and
daily analyst/short-interest snapshots (Yahoo only shows today's values, so history has to be
collected day by day).

Yahoo statements have no filing dates, so availability is estimated conservatively
(quarter end + 45 days, fiscal year end + 90 days) and flagged as estimated.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from stockscreener.fundamentals.facts import Fact
from stockscreener.markets import Market, yahoo_symbol
from stockscreener.providers.base import ProviderError, RateLimiter

log = logging.getLogger(__name__)
EASTERN = ZoneInfo("America/New_York")

# Yahoo statement row -> (metric, sign). Capex is reported negative by Yahoo.
INCOME_ROWS = {
    "Total Revenue": ("revenue", 1),
    "Gross Profit": ("gross_profit", 1),
    "Operating Income": ("operating_income", 1),
    "Net Income Common Stockholders": ("net_income", 1),
    "Diluted EPS": ("eps_diluted", 1),
    "Reconciled Depreciation": ("depreciation", 1),
    "Diluted Average Shares": ("diluted_shares", 1),
}
CASHFLOW_ROWS = {
    "Operating Cash Flow": ("operating_cash_flow", 1),
    "Capital Expenditure": ("capex", -1),
}
BALANCE_ROWS = {
    "Total Assets": ("total_assets", 1),
    "Total Liabilities Net Minority Interest": ("total_liabilities", 1),
    "Stockholders Equity": ("equity", 1),
    "Cash And Cash Equivalents": ("cash", 1),
    "Long Term Debt": ("long_term_debt", 1),
    "Current Debt": ("short_term_debt", 1),
    "Ordinary Shares Number": ("shares_outstanding", 1),
}
UNITLESS = {"eps_diluted": "/shares", "diluted_shares": "shares", "shares_outstanding": "shares"}


@dataclass(frozen=True)
class EstimateRow:
    """Consensus for one forecast period: "0q" (current quarter), "+1q", "0y" (current fiscal
    year), "+1y"."""

    period: str
    eps_avg: float | None = None
    eps_low: float | None = None
    eps_high: float | None = None
    eps_year_ago: float | None = None
    eps_analysts: int | None = None
    eps_growth: float | None = None
    revenue_avg: float | None = None
    revenue_low: float | None = None
    revenue_high: float | None = None
    revenue_analysts: int | None = None
    revenue_growth: float | None = None
    # consensus EPS today and 7/30/60/90 days ago
    eps_current: float | None = None
    eps_7d_ago: float | None = None
    eps_30d_ago: float | None = None
    eps_60d_ago: float | None = None
    eps_90d_ago: float | None = None
    # analysts who raised / lowered their estimate in the last 7/30 days
    up_7d: int | None = None
    up_30d: int | None = None
    down_7d: int | None = None
    down_30d: int | None = None
    currency: str | None = None


@dataclass(frozen=True)
class AnalystSnapshot:
    """Today's analyst and short-interest picture for one stock."""

    estimates: list[EstimateRow]
    # recommendation counts for the current month
    strong_buy: int | None = None
    buy: int | None = None
    hold: int | None = None
    sell: int | None = None
    strong_sell: int | None = None
    recommendation_mean: float | None = None  # 1 = strong buy ... 5 = strong sell
    analysts: int | None = None
    target_mean: float | None = None
    target_median: float | None = None
    target_high: float | None = None
    target_low: float | None = None
    quote_currency: str | None = None  # currency of the price targets
    shares_short: float | None = None
    shares_short_prior: float | None = None
    short_date: date | None = None  # settlement date the short interest refers to
    short_ratio: float | None = None  # days to cover, as Yahoo computes it
    short_pct_float: float | None = None  # fraction, 0.05 = 5%
    short_pct_outstanding: float | None = None
    float_shares: float | None = None
    most_recent_quarter: date | None = None
    next_fiscal_year_end: date | None = None

    def is_empty(self) -> bool:
        return not self.estimates and all(
            getattr(self, f) is None
            for f in (
                "strong_buy",
                "recommendation_mean",
                "analysts",
                "target_mean",
                "shares_short",
                "short_ratio",
            )
        )


@dataclass(frozen=True)
class EarningsInfo:
    upcoming_date: date | None
    eps_estimate: float | None
    revenue_estimate: float | None
    history: list[tuple[date, float | None, float | None, float | None]]
    # (fiscal quarter end, eps actual, eps estimate, surprise %)


def estimated_available(period_end: date, annual: bool) -> datetime:
    lag = 90 if annual else 45
    return datetime.combine(
        period_end + timedelta(days=lag), time(23, 59), tzinfo=EASTERN
    ).astimezone(UTC)


def statement_facts(
    df: pd.DataFrame | None, rows: dict[str, tuple[str, int]], period_type: str, currency: str
) -> list[Fact]:
    """Convert a yfinance statement frame (rows = items, columns = period ends) to facts."""
    out: list[Fact] = []
    if df is None or df.empty:
        return out
    annual = period_type == "FY"
    for item, (metric, sign) in rows.items():
        if item not in df.index:
            continue
        for col, val in df.loc[item].items():
            if val is None or pd.isna(val):
                continue
            end = pd.Timestamp(col).date()
            unit = (
                currency + UNITLESS[metric]
                if metric == "eps_diluted"
                else UNITLESS.get(metric, currency)
            )
            ptype = "I" if rows is BALANCE_ROWS else period_type
            out.append(
                Fact(
                    metric=metric,
                    period_type=ptype,
                    period_start=None,
                    period_end=end,
                    value=float(val) * sign,
                    unit=unit,
                    form=None,
                    accession=None,
                    available_at=estimated_available(end, annual),
                )
            )
    return out


def parse_calendar(cal: dict[str, Any] | None) -> tuple[date | None, float | None, float | None]:
    if not cal:
        return None, None, None
    dates = cal.get("Earnings Date") or []
    upcoming = dates[0] if dates else None
    if isinstance(upcoming, datetime):
        upcoming = upcoming.date()

    def num(key: str) -> float | None:
        v = cal.get(key)
        return float(v) if isinstance(v, int | float) else None

    return upcoming, num("Earnings Average"), num("Revenue Average")


def parse_earnings_history(
    df: pd.DataFrame | None,
) -> list[tuple[date, float | None, float | None, float | None]]:
    out: list[tuple[date, float | None, float | None, float | None]] = []
    if df is None or df.empty:
        return out
    for idx, row in df.iterrows():
        q = pd.Timestamp(idx).date()  # type: ignore[arg-type]

        def num(key: str, row: pd.Series = row) -> float | None:
            v = row.get(key)
            return None if v is None or pd.isna(v) else float(v)

        surprise = num("surprisePercent")
        out.append(
            (
                q,
                num("epsActual"),
                num("epsEstimate"),
                surprise * 100 if surprise is not None else None,
            )
        )
    return out


def _num(v: Any) -> float | None:
    if isinstance(v, dict):  # raw quoteSummary values look like {"raw": 1.2, "fmt": "1.2"}
        v = v.get("raw")
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _int(v: Any) -> int | None:
    f = _num(v)
    return round(f) if f is not None else None


def _epoch_date(v: Any) -> date | None:
    f = _num(v)
    if f is None or f <= 0:
        return None
    try:
        return datetime.fromtimestamp(f, UTC).date()
    except (OverflowError, OSError, ValueError):
        return None


def _rows(df: pd.DataFrame | None) -> dict[str, dict[str, Any]]:
    """{period: {lower-cased column: value}} from a yfinance analysis frame (index = period)."""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for idx, row in df.iterrows():
        out[str(idx)] = {str(k).lower(): v for k, v in row.items()}
    return out


ESTIMATE_PERIODS = ("0q", "+1q", "0y", "+1y")


def parse_estimates(
    earnings: pd.DataFrame | None,
    revenue: pd.DataFrame | None,
    trend: pd.DataFrame | None,
    revisions: pd.DataFrame | None,
) -> list[EstimateRow]:
    e, r, t, v = _rows(earnings), _rows(revenue), _rows(trend), _rows(revisions)
    out = []
    for p in ESTIMATE_PERIODS:
        ep, rp, tp, vp = e.get(p, {}), r.get(p, {}), t.get(p, {}), v.get(p, {})
        if not (ep or rp or tp or vp):
            continue
        cur = ep.get("currency") or tp.get("currency") or vp.get("currency")
        row = EstimateRow(
            period=p,
            eps_avg=_num(ep.get("avg")),
            eps_low=_num(ep.get("low")),
            eps_high=_num(ep.get("high")),
            eps_year_ago=_num(ep.get("yearagoeps")),
            eps_analysts=_int(ep.get("numberofanalysts")),
            eps_growth=_num(ep.get("growth")),
            revenue_avg=_num(rp.get("avg")),
            revenue_low=_num(rp.get("low")),
            revenue_high=_num(rp.get("high")),
            revenue_analysts=_int(rp.get("numberofanalysts")),
            revenue_growth=_num(rp.get("growth")),
            eps_current=_num(tp.get("current")),
            eps_7d_ago=_num(tp.get("7daysago")),
            eps_30d_ago=_num(tp.get("30daysago")),
            eps_60d_ago=_num(tp.get("60daysago")),
            eps_90d_ago=_num(tp.get("90daysago")),
            up_7d=_int(vp.get("uplast7days")),
            up_30d=_int(vp.get("uplast30days")),
            down_7d=_int(vp.get("downlast7days")),
            down_30d=_int(vp.get("downlast30days")),
            currency=str(cur).upper()[:3] if isinstance(cur, str) and cur else None,
        )
        values = [x for k, x in row.__dict__.items() if k not in ("period", "currency")]
        if any(x is not None for x in values):
            out.append(row)
    return out


def parse_recommendations(df: pd.DataFrame | None) -> dict[str, int | None]:
    """Current month's counts from yfinance `recommendations` (rows per period: 0m, -1m...)."""
    keys = {
        "strongbuy": "strong_buy",
        "buy": "buy",
        "hold": "hold",
        "sell": "sell",
        "strongsell": "strong_sell",
    }
    empty: dict[str, int | None] = dict.fromkeys(keys.values())
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return empty
    frame = df.reset_index() if "period" not in df.columns else df
    cols = {str(c).lower(): c for c in frame.columns}
    if "period" not in cols:
        return empty
    current = frame[frame[cols["period"]].astype(str) == "0m"]
    if current.empty:
        return empty
    row = current.iloc[0]
    return {out: _int(row[cols[k]]) if k in cols else None for k, out in keys.items()}


def parse_analyst_snapshot(
    info: dict[str, Any] | None,
    estimates: list[EstimateRow],
    recommendations: pd.DataFrame | None,
) -> AnalystSnapshot:
    i = info or {}
    recs = parse_recommendations(recommendations)
    qc = i.get("currency")
    return AnalystSnapshot(
        estimates=estimates,
        **recs,
        recommendation_mean=_num(i.get("recommendationMean")),
        analysts=_int(i.get("numberOfAnalystOpinions")),
        target_mean=_num(i.get("targetMeanPrice")),
        target_median=_num(i.get("targetMedianPrice")),
        target_high=_num(i.get("targetHighPrice")),
        target_low=_num(i.get("targetLowPrice")),
        quote_currency=str(qc).upper()[:3] if isinstance(qc, str) and qc else None,
        shares_short=_num(i.get("sharesShort")),
        shares_short_prior=_num(i.get("sharesShortPriorMonth")),
        short_date=_epoch_date(i.get("dateShortInterest")),
        short_ratio=_num(i.get("shortRatio")),
        short_pct_float=_num(i.get("shortPercentOfFloat")),
        short_pct_outstanding=_num(i.get("sharesPercentSharesOut")),
        float_shares=_num(i.get("floatShares")),
        most_recent_quarter=_epoch_date(i.get("mostRecentQuarter")),
        next_fiscal_year_end=_epoch_date(i.get("nextFiscalYearEnd")),
    )


class YahooFundamentals:
    name = "yahoo"

    def __init__(self, min_interval: float = 2.0) -> None:
        self._limiter = RateLimiter(min_interval)
        self.requests = 0
        self.errors = 0

    async def _call(self, fn: Any) -> Any:
        await self._limiter.wait()
        self.requests += 1
        try:
            return await asyncio.to_thread(fn)
        except Exception as exc:  # yfinance raises many types
            self.errors += 1
            raise ProviderError(str(exc)[:200]) from exc

    async def earnings(self, symbol: str, market: Market) -> EarningsInfo:
        t = yf.Ticker(yahoo_symbol(symbol, market))
        try:
            cal = await self._call(lambda: t.calendar)
        except ProviderError:
            cal = None
        try:
            hist = await self._call(lambda: t.earnings_history)
        except ProviderError:
            hist = None
        upcoming, eps_est, rev_est = parse_calendar(cal if isinstance(cal, dict) else None)
        return EarningsInfo(upcoming, eps_est, rev_est, parse_earnings_history(hist))

    async def analyst_snapshot(self, symbol: str, market: Market) -> AnalystSnapshot:
        """Estimates, revisions, recommendations, price targets and short interest as Yahoo
        shows them right now. yfinance hides HTTP errors and returns empty data, so an empty
        snapshot is treated as a failure by the caller."""
        t = yf.Ticker(yahoo_symbol(symbol, market))
        info = await self._call(lambda: t.get_info())

        def analysis() -> tuple[Any, ...]:
            # one request: these four share yfinance's cached "earningsTrend" module
            return t.earnings_estimate, t.revenue_estimate, t.eps_trend, t.eps_revisions

        try:
            earn, rev, trend, revisions = await self._call(analysis)
        except ProviderError:
            earn = rev = trend = revisions = None
        try:
            recs = await self._call(lambda: t.recommendations)
        except ProviderError:
            recs = None
        return parse_analyst_snapshot(
            info if isinstance(info, dict) else None,
            parse_estimates(earn, rev, trend, revisions),
            recs,
        )

    async def statements(self, symbol: str, market: Market) -> list[Fact]:
        t = yf.Ticker(yahoo_symbol(symbol, market))
        info = await self._call(lambda: t.get_info())
        currency = str((info or {}).get("financialCurrency") or "USD").upper()
        frames = {
            "qi": lambda: t.quarterly_income_stmt,
            "qc": lambda: t.quarterly_cashflow,
            "qb": lambda: t.quarterly_balance_sheet,
            "ai": lambda: t.income_stmt,
            "ac": lambda: t.cashflow,
            "ab": lambda: t.balance_sheet,
        }
        got: dict[str, pd.DataFrame | None] = {}
        for key, fn in frames.items():
            try:
                got[key] = await self._call(fn)
            except ProviderError as exc:
                log.info("Yahoo %s %s failed: %s", symbol, key, exc)
                got[key] = None
        facts = (
            statement_facts(got["qi"], INCOME_ROWS, "Q", currency)
            + statement_facts(got["qc"], CASHFLOW_ROWS, "Q", currency)
            + statement_facts(got["qb"], BALANCE_ROWS, "Q", currency)
            + statement_facts(got["ai"], INCOME_ROWS, "FY", currency)
            + statement_facts(got["ac"], CASHFLOW_ROWS, "FY", currency)
            + statement_facts(got["ab"], BALANCE_ROWS, "FY", currency)
        )
        # Balance-sheet rows appear in both quarterly and annual frames: keep one per date.
        seen: set[tuple[str, str, date]] = set()
        unique = []
        for f in sorted(facts, key=lambda f: f.available_at):
            k = (f.metric, f.period_type, f.period_end)
            if k not in seen:
                seen.add(k)
                unique.append(f)
        return unique
