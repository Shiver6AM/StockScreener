"""Yahoo Finance fundamentals (via yfinance): earnings calendar/history for all stocks, and
financial statements for companies that don't file with the SEC (most TSX-only issuers).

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
