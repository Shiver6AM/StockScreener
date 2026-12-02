"""PointInTimeView: the only way scoring code reads data.

`PitData` holds everything loaded for one security over a window. `PitData.view(as_of)`
returns a `PointInTimeView` that only ever returns rows with `available_at <= as_of`, so the
same `score()` can run for today, for every day of a score-history chart, or (Phase 5) for
every day of a backtest without seeing the future.
"""

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TORONTO = ZoneInfo("America/Toronto")
# Earnings dates are normally announced weeks ahead. With no record of when a date was
# announced, a past report counts as "known" this many days before it happened.
EARNINGS_DATE_KNOWN_DAYS = 14


@dataclass(frozen=True)
class SecurityRef:
    id: int
    symbol: str
    market: str
    currency: str


@dataclass(frozen=True)
class SignalObs:
    signal_type: str
    date: date
    score: float
    value: float | None
    available_at: datetime
    details: dict[str, object] | None = None


@dataclass(frozen=True)
class NewsRecord:
    item_id: int
    title: str
    url: str
    source_id: int
    source_name: str
    author_id: int | None
    author_name: str | None
    available_at: datetime
    sentiment: float
    confidence: float
    relevance: float
    source_weight: float
    author_weight: float
    author_muted: bool
    events: tuple[str, ...] = ()


@dataclass(frozen=True)
class BarObs:
    date: date
    close: float
    volume: float
    available_at: datetime  # session close


@dataclass(frozen=True)
class FxObs:
    date: date
    usdcad: float  # CAD per 1 USD
    available_at: datetime


@dataclass(frozen=True)
class EarningsObs:
    event_date: date
    known_at: datetime  # when the date could first have been known


def fx_available_at(d: date) -> datetime:
    """Bank of Canada publishes around 16:30 Toronto time; count it as known at 17:00."""
    return datetime.combine(d, time(17, 0), TORONTO)


def earnings_known_at(event_date: date, status: str, updated_at: datetime | None) -> datetime:
    scheduled = datetime.combine(
        event_date - timedelta(days=EARNINGS_DATE_KNOWN_DAYS), time(0), TORONTO
    )
    if status == "upcoming" and updated_at is not None:
        return min(updated_at, scheduled)  # we saw it on the calendar at updated_at
    return scheduled


class _Series:
    """Rows sorted by available_at, for fast 'everything known by as_of' lookups."""

    def __init__(self, rows: Iterable[SignalObs]) -> None:
        self.rows = sorted(rows, key=lambda r: (r.available_at, r.date))
        self.keys = [r.available_at for r in self.rows]

    def end(self, as_of: datetime) -> int:
        """Number of rows known at `as_of` (rows[:end] are known)."""
        return bisect_right(self.keys, as_of)

    def known(self, as_of: datetime) -> Sequence[SignalObs]:
        return self.rows[: self.end(as_of)]

    def known_after(self, as_of: datetime, since: datetime) -> Sequence[SignalObs]:
        """Rows with since < available_at <= as_of."""
        return self.rows[bisect_right(self.keys, since) : self.end(as_of)]


@dataclass
class PitData:
    security: SecurityRef
    signals: list[SignalObs] = field(default_factory=list)
    news: list[NewsRecord] = field(default_factory=list)
    bars: list[BarObs] = field(default_factory=list)
    fx: list[FxObs] = field(default_factory=list)
    earnings: list[EarningsObs] = field(default_factory=list)

    def __post_init__(self) -> None:
        by_type: dict[str, list[SignalObs]] = {}
        for s in self.signals:
            by_type.setdefault(s.signal_type, []).append(s)
        self._series = {k: _Series(v) for k, v in by_type.items()}
        self.news = sorted(self.news, key=lambda n: n.available_at)
        self._news_keys = [n.available_at for n in self.news]
        self.bars = sorted(self.bars, key=lambda b: b.available_at)
        self._bar_keys = [b.available_at for b in self.bars]
        self.fx = sorted(self.fx, key=lambda f: f.available_at)
        self._fx_keys = [f.available_at for f in self.fx]

    def view(self, as_of: datetime) -> "PointInTimeView":
        if as_of.tzinfo is None:
            raise ValueError("as_of must be timezone-aware")
        return PointInTimeView(self, as_of)


class PointInTimeView:
    """Read-only access to one security's data as it was known at `as_of`."""

    def __init__(self, data: PitData, as_of: datetime) -> None:
        self._d = data
        self.as_of = as_of
        self.security = data.security

    # --- signals -----------------------------------------------------------------------
    def latest_signal(self, signal_type: str, max_age: timedelta) -> SignalObs | None:
        series = self._d._series.get(signal_type)
        if series is None:
            return None
        end = series.end(self.as_of)
        if not end:
            return None
        # newest trading day among the last few rows known
        latest = max(series.rows[max(0, end - 8) : end], key=lambda r: r.date)
        if latest.available_at < self.as_of - max_age:
            return None
        return latest

    def events(self, signal_types: Iterable[str], since: datetime) -> list[SignalObs]:
        out: list[SignalObs] = []
        for t in signal_types:
            series = self._d._series.get(t)
            if series is None:
                continue
            out.extend(series.known_after(self.as_of, since))
        return out

    def has_any_signal(self, prefixes: tuple[str, ...], max_age: timedelta) -> bool:
        for t, series in self._d._series.items():
            if t.startswith(prefixes):
                end = series.end(self.as_of)
                if end and series.keys[end - 1] >= self.as_of - max_age:
                    return True
        return False

    # --- news --------------------------------------------------------------------------
    def news(self, since: datetime) -> list[NewsRecord]:
        lo = bisect_right(self._d._news_keys, since)
        end = bisect_right(self._d._news_keys, self.as_of)
        return self._d.news[lo:end]

    # --- prices / fx / earnings --------------------------------------------------------
    def last_bar_date(self) -> date | None:
        end = bisect_right(self._d._bar_keys, self.as_of)
        return self._d.bars[end - 1].date if end else None

    def avg_traded_value(self, sessions: int = 20) -> float | None:
        """Average close x volume over the last `sessions` known bars (local currency)."""
        end = bisect_right(self._d._bar_keys, self.as_of)
        bars = self._d.bars[max(0, end - sessions) : end]
        if len(bars) < min(sessions, 5):
            return None
        return sum(b.close * b.volume for b in bars) / len(bars)

    def usd_per_unit(self, currency: str) -> float | None:
        if currency == "USD":
            return 1.0
        if currency != "CAD":
            return None
        end = bisect_right(self._d._fx_keys, self.as_of)
        if not end:
            return None
        return 1.0 / self._d.fx[end - 1].usdcad

    def next_earnings(self) -> date | None:
        today = self.as_of.astimezone(TORONTO).date()
        known = [
            e.event_date
            for e in self._d.earnings
            if e.known_at <= self.as_of and e.event_date >= today
        ]
        return min(known) if known else None
