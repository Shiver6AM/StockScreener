"""Rebuild a security's history for a backtest and score it on every session.

Stored signals only cover the last ~400 days, so a backtest recomputes them from the full
price and filing history with the same functions the nightly jobs use. That is safe because
every signal is causal (a day's value depends only on data public by its close; see
tests/lookahead/test_signal_causality.py), and each score still goes through the same
`PointInTimeView` + `score()` as live scores.
"""

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import polars as pl

from stockscreener.fundamentals.facts import Fact
from stockscreener.fundamentals.signals import (
    cluster_buy_events,
    cluster_buy_score,
    daily_panel,
    fundamental_signal_frame,
)
from stockscreener.markets import session_close_utc, sessions
from stockscreener.prices import with_adjusted_close
from stockscreener.providers.base import BAR_SCHEMA
from stockscreener.scoring.catalog import CATEGORIES, EVENT_PREFIXES, GROUPS
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.data import lookbacks
from stockscreener.scoring.engine import NEWS_LOOKBACK_DAYS, score
from stockscreener.scoring.pit import (
    BarObs,
    EarningsObs,
    FxObs,
    NewsRecord,
    PitData,
    SecurityRef,
    SignalObs,
)
from stockscreener.technicals.signals import signal_frame

CAT_KEYS: list[str] = list(CATEGORIES)
GROUP_KEYS: list[str] = [g.key for g in GROUPS]


def _empty_bars() -> pl.DataFrame:
    return pl.DataFrame(schema=BAR_SCHEMA)


@dataclass
class SecurityInputs:
    """Everything stored about one security that a backtest needs (from the database, or
    built by tests)."""

    ref: SecurityRef
    sector: str | None = None
    bars: pl.DataFrame = field(default_factory=_empty_bars)  # raw daily bars (BAR_SCHEMA)
    facts: list[Fact] = field(default_factory=list)
    trades: pl.DataFrame | None = None  # insider transactions (see load_trades)
    db_events: list[SignalObs] = field(default_factory=list)  # earnings surprises, news events
    news: list[NewsRecord] = field(default_factory=list)
    earnings: list[EarningsObs] = field(default_factory=list)


@dataclass
class PriceSeries:
    """Dividend-adjusted daily prices (total return), for fills and returns."""

    dates: list[date]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    index: dict[date, int]
    # dividend on each day as a share of the previous close (0 on most days): for the tax
    # withheld on dividends (A2); the adjusted prices already include the dividend itself
    div_yield: np.ndarray | None = None

    def last_index_on_or_before(self, d: date) -> int | None:
        i = bisect_right(self.dates, d)
        return i - 1 if i else None


def price_series(bars: pl.DataFrame) -> PriceSeries:
    if bars.is_empty():
        e = np.zeros(0)
        return PriceSeries([], e, e, e, e, {})
    df = (
        with_adjusted_close(bars.sort("date"))
        # a bar without a usable close is treated like a day with no trading (halt)
        .filter(
            pl.col("close").is_not_null()
            & pl.col("close").is_finite()
            & (pl.col("close") > 0)
            & pl.col("adj_close").is_not_null()
            & pl.col("adj_close").is_finite()
            & (pl.col("adj_close") > 0)
        )
        .with_columns((pl.col("adj_close") / pl.col("close")).alias("_f"))
    )
    if df.is_empty():
        e = np.zeros(0)
        return PriceSeries([], e, e, e, e, {})
    dates = df.get_column("date").to_list()
    f = df.get_column("_f").to_numpy()

    def col(c: str) -> np.ndarray:
        out: np.ndarray = np.asarray(df.get_column(c).fill_null(np.nan).to_numpy(), dtype=float) * f
        return out

    close = col("close")
    opn = col("open")
    opn = np.where(np.isfinite(opn) & (opn > 0), opn, close)
    high = np.fmax(col("high"), np.fmax(opn, close))
    low = np.fmin(col("low"), np.fmin(opn, close))
    prev_f = np.concatenate(([f[0]], f[:-1])) if len(f) else f
    dy = np.where(f > 0, 1 - prev_f / f, 0.0)
    dy = np.where(np.isfinite(dy) & (dy > 1e-9), dy, 0.0)
    return PriceSeries(dates, opn, high, low, close, {d: i for i, d in enumerate(dates)}, dy)


@dataclass
class ScoreSeries:
    """One security's score at each session close in the test window."""

    dates: list[date]
    composite: np.ndarray
    confidence: np.ndarray
    ratings: list[str]
    cat_score: np.ndarray  # (n, len(CAT_KEYS)), NaN = no data
    grp_points: np.ndarray  # (n, len(GROUP_KEYS)): each group's points, NaN = no data
    top_group: list[str | None]
    index: dict[date, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.index = {d: i for i, d in enumerate(self.dates)}


@dataclass(frozen=True)
class EventHit:
    signal_type: str
    date: date
    score: float


@dataclass
class Prepared:
    ref: SecurityRef
    prices: PriceSeries
    scores: ScoreSeries
    events: list[EventHit]
    has_fundamentals: bool
    first_news: date | None
    sector: str | None = None


def signal_obs(frame: pl.DataFrame, market: str, since: date, until: date) -> list[SignalObs]:
    """Signal rows dated in [since, until], known at their session's close."""
    rows = frame.filter(pl.col("date").is_between(since, until)).select(
        "signal_type", "date", "score", "value"
    )
    return [
        SignalObs(t, d, float(s), v, session_close_utc(market, d))
        for t, d, s, v in rows.iter_rows()
    ]


def build_pit(
    inp: SecurityInputs,
    benchmark: pl.DataFrame | None,
    fx_frame: pl.DataFrame | None,
    fx_obs: list[FxObs],
    start: date,
    end: date,
    config: ModelConfig,
) -> tuple[PitData, list[EventHit]]:
    ref = inp.ref
    cont_back, event_back = lookbacks([config])
    since = start - max(cont_back, event_back)
    tech = signal_frame(inp.bars, benchmark, config.technicals)
    signals = signal_obs(tech, ref.market, since, end)
    trades = inp.trades if inp.trades is not None else pl.DataFrame()
    if inp.facts:
        panel = daily_panel(
            inp.facts, inp.bars, trades, fx_frame, ref.market, ref.currency, inp.sector
        )
        signals += signal_obs(fundamental_signal_frame(panel), ref.market, since, end)
    if inp.trades is not None and not inp.trades.is_empty():
        for d, avail, n in cluster_buy_events(inp.trades):
            if since <= d <= end:
                signals.append(
                    SignalObs("event.insider_cluster_buy", d, cluster_buy_score(n), n, avail)
                )
    signals += [e for e in inp.db_events if since <= e.date <= end]
    bar_since = start - timedelta(days=40)
    bars = [
        BarObs(d, float(c), float(v or 0), session_close_utc(ref.market, d))
        for d, c, v in inp.bars.filter(pl.col("date").is_between(bar_since, end))
        .select("date", "close", "volume")
        .iter_rows()
    ]
    news_since = session_close_utc(ref.market, start) - timedelta(days=NEWS_LOOKBACK_DAYS + 1)
    news = [n for n in inp.news if n.available_at > news_since]
    pit = PitData(ref, signals=signals, news=news, bars=bars, fx=fx_obs, earnings=inp.earnings)
    events = sorted(
        (
            EventHit(s.signal_type, s.date, s.score)
            for s in signals
            if s.signal_type.startswith(EVENT_PREFIXES) and start <= s.date <= end
        ),
        key=lambda e: (e.date, e.signal_type),
    )
    return pit, events


def score_series(
    ref: SecurityRef, pit: PitData, days: list[date], config: ModelConfig
) -> ScoreSeries:
    n = len(days)
    composite = np.zeros(n)
    confidence = np.zeros(n, dtype=np.int16)
    ratings: list[str] = []
    cat = np.full((n, len(CAT_KEYS)), np.nan, dtype=np.float32)
    grp = np.full((n, len(GROUP_KEYS)), np.nan, dtype=np.float32)
    tops: list[str | None] = []
    cat_i = {k: i for i, k in enumerate(CAT_KEYS)}
    grp_i = {k: i for i, k in enumerate(GROUP_KEYS)}
    for k, d in enumerate(days):
        as_of = session_close_utc(ref.market, d)
        res = score(ref, as_of, pit.view(as_of), config)
        composite[k] = res.composite
        confidence[k] = res.confidence
        ratings.append(res.rating)
        for c in res.categories:
            if c.score is not None:
                cat[k, cat_i[c.key]] = c.score
        pts: dict[str, float] = {}
        for ct in res.contributions:
            pts[ct.group] = pts.get(ct.group, 0.0) + ct.points
        for g, p in pts.items():
            grp[k, grp_i[g]] = p
        tops.append(max(pts, key=lambda g: abs(pts[g])) if pts else None)
    return ScoreSeries(days, composite, confidence, ratings, cat, grp, tops)


def prepare(
    inp: SecurityInputs,
    benchmark: pl.DataFrame | None,
    fx_frame: pl.DataFrame | None,
    fx_obs: list[FxObs],
    start: date,
    end: date,
    config: ModelConfig,
) -> Prepared:
    """Prices, a score for every session in [start, end] that has a price, and the events."""
    prices = price_series(inp.bars)
    pit, events = build_pit(inp, benchmark, fx_frame, fx_obs, start, end, config)
    days = [d for d in sessions(inp.ref.market, start, end) if d in prices.index]
    scores = score_series(inp.ref, pit, days, config)
    first_news = min((n.available_at for n in inp.news), default=None)
    return Prepared(
        inp.ref,
        prices,
        scores,
        events,
        has_fundamentals=bool(inp.facts),
        first_news=first_news.date() if first_news else None,
        sector=inp.sector,
    )
