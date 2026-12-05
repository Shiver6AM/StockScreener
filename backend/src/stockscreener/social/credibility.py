"""Track records of social accounts and communities (weekly job).

Each post with a clear tone (|sentiment| >= 0.2) about a stock is a "call": bullish or
bearish. Its outcome is the stock's return over the next 5 trading sessions minus the
market's (S&P 500 for US stocks, TSX 60 for Canadian ones), from the first close after the
post. A call is right when the stock beat the market after a bullish call, or lagged it
after a bearish one.

Credibility = the share of right calls, shrunk toward 50% for accounts with few calls (as if
each had 5 right and 5 wrong to start with). Weight in the signals = 1 + 3 x (credibility -
0.5), kept between 0.25 and 2: a coin-flip account counts 1, a good one up to 2, a poor one
down to 0.25. Only outcomes complete by a date count for that date (no look-ahead).
"""

from bisect import bisect_left
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import datetime

HORIZON_SESSIONS = 5
MIN_TONE = 0.2
PRIOR = 5.0  # pseudo right + wrong calls each
MIN_WEIGHT, MAX_WEIGHT = 0.25, 2.0
MIN_CALLS_SHOWN = 5  # leaderboard


@dataclass(frozen=True)
class Call:
    key: Hashable  # e.g. ("author", 12) or ("source", 3)
    security_id: int
    available_at: datetime
    direction: int  # +1 bullish, -1 bearish


@dataclass(frozen=True)
class Outcome:
    key: Hashable
    direction: int
    excess: float  # stock return minus market return over the horizon
    resolved_at: datetime  # close of the last session of the horizon


@dataclass(frozen=True)
class Credibility:
    calls: int
    right: int
    hit_rate: float  # raw
    score: float  # shrunk toward 0.5
    avg_excess: float  # average excess return in the call's direction
    weight: float


def direction_of(sentiment: float) -> int:
    if sentiment >= MIN_TONE:
        return 1
    if sentiment <= -MIN_TONE:
        return -1
    return 0


# per security: sorted (session close UTC, adjusted close)
Series = list[tuple[datetime, float]]


def _ret(series: Series, after: datetime) -> tuple[float, datetime] | None:
    closes = [c for c, _ in series]
    i = bisect_left(closes, after)
    j = i + HORIZON_SESSIONS
    if j >= len(series) or series[i][1] <= 0:
        return None
    return series[j][1] / series[i][1] - 1, series[j][0]


def outcomes(
    calls: Iterable[Call],
    prices: dict[int, Series],
    benchmark_of: dict[int, Series],
) -> list[Outcome]:
    """Calls whose horizon is complete in the price data, with their excess return."""
    out: list[Outcome] = []
    for c in calls:
        s = prices.get(c.security_id)
        b = benchmark_of.get(c.security_id)
        if not s or not b or c.direction == 0:
            continue
        r = _ret(s, c.available_at)
        if r is None:
            continue
        # market over the same sessions: entry = first benchmark close at/after the post
        rb = _ret(b, c.available_at)
        if rb is None:
            continue
        out.append(Outcome(c.key, c.direction, r[0] - rb[0], max(r[1], rb[1])))
    return out


def weight_for(score: float) -> float:
    return round(max(MIN_WEIGHT, min(MAX_WEIGHT, 1 + 3 * (score - 0.5))), 4)


def credibility(outcomes_: Iterable[Outcome], as_of: datetime) -> dict[Hashable, Credibility]:
    """Each key's record from outcomes complete by `as_of`."""
    acc: dict[Hashable, list[Outcome]] = {}
    for o in outcomes_:
        if o.resolved_at <= as_of:
            acc.setdefault(o.key, []).append(o)
    out: dict[Hashable, Credibility] = {}
    for key, os in acc.items():
        n = len(os)
        right = sum(1 for o in os if o.direction * o.excess > 0)
        score = (right + PRIOR) / (n + 2 * PRIOR)
        out[key] = Credibility(
            calls=n,
            right=right,
            hit_rate=round(right / n, 4),
            score=round(score, 4),
            avg_excess=round(sum(o.direction * o.excess for o in os) / n, 5),
            weight=weight_for(score),
        )
    return out
