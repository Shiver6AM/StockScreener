"""A small synthetic market for backtest tests (no database): three US stocks, one TSX stock,
SPY/XIU benchmarks, news, earnings dates and USD/CAD rates. `perturbed(world, cut)` rewrites
everything that only became public after the close of `cut`, so tests can check that the
past never changes."""

import math
import random
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

import polars as pl

from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.history import Prepared, SecurityInputs, prepare
from stockscreener.backtest.simulate import FxTable, SimResult, SimSecurity, simulate
from stockscreener.markets import Market, session_close_utc, sessions
from stockscreener.providers.base import BAR_SCHEMA
from stockscreener.scoring.config import ModelConfig, swing_default
from stockscreener.scoring.pit import (
    TORONTO,
    EarningsObs,
    FxObs,
    NewsRecord,
    SecurityRef,
    fx_available_at,
)

START_HISTORY = date(2022, 1, 3)
END_HISTORY = date(2024, 6, 28)
BT_START = date(2023, 1, 3)
BT_END = date(2024, 6, 28)


def walk_bars(
    market: Market, start: date, end: date, seed: int, drift: float = 0.0004
) -> pl.DataFrame:
    rnd = random.Random(seed)  # noqa: S311 (test data)
    days = sessions(market, start, end)
    closes, opens, highs, lows = [], [], [], []
    price = 50.0 + seed
    for i, _ in enumerate(days):
        o = price * (1 + rnd.gauss(0, 0.004))
        price = max(1.0, price * (1 + drift + rnd.gauss(0, 0.018) + 0.01 * math.sin(i / 23)))
        closes.append(price)
        opens.append(o)
        highs.append(max(o, price) * (1 + abs(rnd.gauss(0, 0.006))))
        lows.append(min(o, price) * (1 - abs(rnd.gauss(0, 0.006))))
    return pl.DataFrame(
        {
            "date": days,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [2_000_000 + 1000 * (i % 7) for i in range(len(days))],
            "dividend": [0.0] * len(days),
            "split_ratio": [1.0] * len(days),
        },
        schema=BAR_SCHEMA,
    )


def _news(item_id: int, at: datetime, sentiment: float) -> NewsRecord:
    return NewsRecord(
        item_id=item_id,
        title=f"Story {item_id}",
        url=f"https://example.com/{item_id}",
        source_id=1,
        source_name="Wire",
        author_id=None,
        author_name=None,
        available_at=at,
        sentiment=sentiment,
        confidence=0.9,
        relevance=1.0,
        source_weight=1.0,
        author_weight=1.0,
        author_muted=False,
        events=(),
    )


@dataclass
class World:
    inputs: list[SecurityInputs]
    benchmarks: dict[str, pl.DataFrame]
    fx: list[FxObs]
    membership: dict[int, list[tuple[date, date | None]] | None] = field(default_factory=dict)


SECS = [
    SecurityRef(1, "AAA", "US", "USD"),
    SecurityRef(2, "BBB", "US", "USD"),
    SecurityRef(3, "CCC", "US", "USD"),
    SecurityRef(4, "DDD", "TSX", "CAD"),
]


def world() -> World:
    inputs = []
    for k, ref in enumerate(SECS):
        bars = walk_bars(
            Market(ref.market), START_HISTORY, END_HISTORY, seed=11 + k, drift=0.0008 - 0.0004 * k
        )
        rnd = random.Random(100 + k)  # noqa: S311
        news = [
            _news(
                1000 * ref.id + i,
                session_close_utc(ref.market, d) - timedelta(hours=rnd.randint(1, 30)),
                rnd.uniform(-0.8, 0.9),
            )
            for i, d in enumerate(
                sessions(ref.market, BT_START - timedelta(days=60), END_HISTORY)[::4]
            )
        ]
        earnings = [
            EarningsObs(d, datetime.combine(d - timedelta(days=14), time(0), TORONTO))
            for d in (
                date(2023, 2, 1),
                date(2023, 5, 3),
                date(2023, 8, 2),
                date(2023, 11, 1),
                date(2024, 2, 1),
                date(2024, 5, 1),
            )
        ]
        inputs.append(
            SecurityInputs(ref=ref, sector="Industrials", bars=bars, news=news, earnings=earnings)
        )
    benchmarks = {
        "US": walk_bars(Market.US, START_HISTORY, END_HISTORY, seed=1, drift=0.0003),
        "TSX": walk_bars(Market.TSX, START_HISTORY, END_HISTORY, seed=2, drift=0.0002),
    }
    fx = [
        FxObs(d, 1.30 + 0.05 * math.sin(i / 40), fx_available_at(d))
        for i, d in enumerate(sessions(Market.TSX, START_HISTORY, END_HISTORY))
    ]
    # CCC only joins the list in June 2023; BBB leaves it in March 2024
    membership: dict[int, list[tuple[date, date | None]] | None] = {
        1: None,
        2: [(date(2020, 1, 1), date(2024, 3, 1))],
        3: [(date(2023, 6, 1), None)],
        4: None,
    }
    return World(inputs, benchmarks, fx, membership)


def perturbed(w: World, cut: date, seed: int) -> World:
    """Same world up to the close of `cut`; everything published later is different."""
    rnd = random.Random(seed)  # noqa: S311

    def _bars(df: pl.DataFrame, market: str) -> pl.DataFrame:
        old = df.filter(pl.col("date") <= cut)
        new = walk_bars(Market(market), START_HISTORY, END_HISTORY, seed=500 + seed, drift=-0.002)
        new = new.filter(pl.col("date") > cut).with_columns(
            (pl.col(c) * (0.3 + rnd.random())).alias(c) for c in ("open", "high", "low", "close")
        )
        return pl.concat([old, new])

    inputs = []
    for inp in w.inputs:
        close = session_close_utc(inp.ref.market, cut)
        news = [n for n in inp.news if n.available_at <= close] + [
            _news(900_000 + i, close + timedelta(minutes=1 + 300 * i), -1.0) for i in range(40)
        ]
        earnings = [*inp.earnings, EarningsObs(cut + timedelta(days=2), close + timedelta(hours=2))]
        inputs.append(
            replace(inp, bars=_bars(inp.bars, inp.ref.market), news=news, earnings=earnings)
        )
    fx = [f for f in w.fx if f.available_at <= session_close_utc("US", cut)]
    # includes a rate dated `cut` itself (published at 17:00, after the 16:00 close)
    fx += [
        FxObs(f.date, 2.5, f.available_at)
        for f in w.fx
        if f.available_at > session_close_utc("US", cut)
    ]
    benchmarks = {m: _bars(b, m) for m, b in w.benchmarks.items()}
    return World(inputs, benchmarks, fx, w.membership)


def fx_frame(fx: list[FxObs]) -> pl.DataFrame:
    return pl.DataFrame(
        {"date": [f.date for f in fx], "rate": [f.usdcad for f in fx]},
        schema={"date": pl.Date, "rate": pl.Float64},
    )


def prepare_all(
    w: World, config: ModelConfig, start: date = BT_START, end: date = BT_END
) -> list[Prepared]:
    frame = fx_frame(w.fx)
    return [
        prepare(inp, w.benchmarks[inp.ref.market], frame, w.fx, start, end, config)
        for inp in w.inputs
    ]


def run(
    w: World,
    strategy: StrategyConfig | None = None,
    config: ModelConfig | None = None,
    start: date = BT_START,
    end: date = BT_END,
    base: str = "CAD",
) -> tuple[list[Prepared], SimResult]:
    config = config or swing_default()
    strategy = strategy or StrategyConfig(
        min_confidence=0, entry_ratings=["Strong Buy", "Buy"], max_positions=2
    )
    prepared = prepare_all(w, config, start, end)
    sims = [
        SimSecurity(p.ref, p.ref.symbol, p.prices, p.scores, w.membership.get(p.ref.id))
        for p in prepared
    ]
    bench = {m: prepare_benchmark(b) for m, b in w.benchmarks.items()}
    res = simulate(sims, bench, FxTable(w.fx), strategy, start, end, base)
    return prepared, res


def prepare_benchmark(bars: pl.DataFrame):  # type: ignore[no-untyped-def]
    from stockscreener.backtest.history import price_series

    return price_series(bars)
