"""Tiny hand-made worlds for the risk-rule tests (A2)."""

from datetime import date

import numpy as np

from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.history import CAT_KEYS, GROUP_KEYS, PriceSeries, ScoreSeries
from stockscreener.backtest.simulate import FxTable, SimResult, SimSecurity, simulate
from stockscreener.markets import Market, sessions
from stockscreener.scoring.config import Thresholds
from stockscreener.scoring.pit import SecurityRef

START, END = date(2024, 1, 2), date(2024, 4, 30)
DAYS = sessions(Market.US, START, END)


def prices(values: list[float], div_yield: list[float] | None = None) -> PriceSeries:
    v = np.asarray(values, dtype=float)
    dates = DAYS[: len(v)]
    dy = np.asarray(div_yield, dtype=float) if div_yield is not None else None
    return PriceSeries(dates, v, v, v, v, {d: i for i, d in enumerate(dates)}, dy)


def scores(values: list[float]) -> ScoreSeries:
    n = len(values)
    th = Thresholds()
    return ScoreSeries(
        DAYS[:n],
        np.asarray(values, dtype=float),
        np.full(n, 80),
        [th.rating(x) for x in values],
        np.full((n, len(CAT_KEYS)), np.nan),
        np.full((n, len(GROUP_KEYS)), np.nan),
        [None] * n,
    )


def sec(
    sid: int,
    score: list[float] | float,
    price: list[float] | float = 100.0,
    sector: str | None = None,
    div_yield: list[float] | None = None,
) -> SimSecurity:
    n = len(DAYS)
    sc = score if isinstance(score, list) else [score] * n
    pr = price if isinstance(price, list) else [price] * n
    return SimSecurity(
        SecurityRef(sid, f"S{sid}", "US", "USD"),
        f"S{sid}",
        prices(pr, div_yield),
        scores(sc),
        None,
        sector,
    )


def strategy(**over: object) -> StrategyConfig:
    base: dict[str, object] = {
        "max_positions": 3,
        "rebalance_every": 1,
        "stop_loss_pct": None,
        "max_hold_sessions": None,
        "reentry_cooldown_sessions": 0,
        "min_confidence": 0,
        "slippage_bps": 0,
        "initial_capital": 30_000,
    }
    base.update(over)
    return StrategyConfig.model_validate(base)


def run(secs: list[SimSecurity], st: StrategyConfig, index: list[float] | None = None) -> SimResult:
    bench = {"US": prices(index if index is not None else [100.0] * len(DAYS))}
    return simulate(secs, bench, FxTable([]), st, START, END, "USD")
