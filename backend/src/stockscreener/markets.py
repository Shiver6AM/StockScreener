"""Markets, trading calendars and ticker symbol conventions.

Canonical symbols (what users type and what we store with the market):
  US:  AAPL, BRK.B           -> market "US",  stored symbol "AAPL" / "BRK.B"
  TSX: RY.TO, BBD.B.TO       -> market "TSX", stored symbol "RY"   / "BBD.B"
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd


class Market(StrEnum):
    US = "US"
    TSX = "TSX"


@dataclass(frozen=True)
class MarketInfo:
    market: Market
    calendar_code: str  # exchange_calendars code (ISO MIC)
    timezone: ZoneInfo
    currency: str
    country: str
    benchmark_symbol: str  # canonical display symbol of the benchmark ETF
    display_suffix: str


MARKETS: dict[Market, MarketInfo] = {
    Market.US: MarketInfo(Market.US, "XNYS", ZoneInfo("America/New_York"), "USD", "US", "SPY", ""),
    Market.TSX: MarketInfo(
        Market.TSX, "XTSE", ZoneInfo("America/Toronto"), "CAD", "CA", "XIU.TO", ".TO"
    ),
}


class SymbolError(ValueError):
    """The text isn't a valid ticker symbol."""


def parse_symbol(text: str) -> tuple[str, Market]:
    """Parse user input like 'aapl', 'BRK-B', 'RY.TO' or 'BBD-B.TO' into (symbol, market)."""
    s = text.strip().upper()
    if not s:
        raise SymbolError("Enter a ticker symbol.")
    market = Market.US
    if s.endswith(".TO"):
        market, s = Market.TSX, s[: -len(".TO")]
    s = s.replace("-", ".").replace("/", ".")
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.")
    if not s or len(s) > 12 or not set(s) <= allowed or s.startswith(".") or s.endswith("."):
        raise SymbolError(f"'{text}' doesn't look like a ticker symbol.")
    return s, market


def display_symbol(symbol: str, market: Market | str) -> str:
    return symbol + MARKETS[Market(market)].display_suffix


def yahoo_symbol(symbol: str, market: Market | str) -> str:
    """Yahoo uses '-' for share classes: BRK.B -> BRK-B, BBD.B (TSX) -> BBD-B.TO."""
    return symbol.replace(".", "-") + MARKETS[Market(market)].display_suffix


# exchange_calendars' default range starts exactly 20 years before today, a boundary that moves
# every day: price histories (20 years, more for former index members) fell off its start and
# raised DateOutOfBounds. A fixed early start covers every bar we store.
CALENDAR_START = "1970-01-01"


@lru_cache
def calendar(market: Market | str) -> xcals.ExchangeCalendar:
    return xcals.get_calendar(MARKETS[Market(market)].calendar_code, start=CALENDAR_START)


def sessions(market: Market | str, start: date, end: date) -> list[date]:
    """Trading days in [start, end]."""
    if end < start:
        return []
    cal = calendar(market)
    first, last = cal.first_session.date(), cal.last_session.date()
    start, end = max(start, first), min(end, last)
    if end < start:
        return []
    return [d.date() for d in cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))]


def last_completed_session(market: Market | str, now: datetime | None = None) -> date:
    """Most recent session whose close (plus a 30-minute settle buffer) has passed."""
    now = now or datetime.now(UTC)
    cal = calendar(market)
    probe = now.date() + timedelta(days=1)
    for _ in range(15):
        ts = pd.Timestamp(probe)
        if cal.is_session(ts):
            close = cal.session_close(ts).to_pydatetime()
            if close + timedelta(minutes=30) <= now:
                return probe
        probe -= timedelta(days=1)
    raise RuntimeError("No completed session found in the last two weeks.")


@lru_cache(maxsize=65536)
def session_open_utc(market: Market | str, day: date) -> datetime:
    """When a session opens (UTC). Outside the calendar: 09:30 local."""
    cal = calendar(market)
    ts = pd.Timestamp(day)
    in_range = cal.first_session <= ts <= cal.last_session
    if in_range and cal.is_session(ts):
        opened: datetime = cal.session_open(ts).to_pydatetime()
        return opened.astimezone(UTC)
    tz = MARKETS[Market(market)].timezone
    return datetime.combine(day, time(9, 30), tzinfo=tz).astimezone(UTC)


@lru_cache(maxsize=65536)
def session_close_utc(market: Market | str, day: date) -> datetime:
    """When a session's closing data becomes available (its close time, UTC)."""
    cal = calendar(market)
    ts = pd.Timestamp(day)
    in_range = cal.first_session <= ts <= cal.last_session
    if in_range and cal.is_session(ts):
        close: datetime = cal.session_close(ts).to_pydatetime()
        return close.astimezone(UTC)
    tz = MARKETS[Market(market)].timezone
    return datetime.combine(day, time(16, 0), tzinfo=tz).astimezone(UTC)
