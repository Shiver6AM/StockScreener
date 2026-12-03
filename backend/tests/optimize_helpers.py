"""A bigger synthetic market for optimizer tests: 12 US and 2 TSX stocks (enough for a daily
rank correlation), built like tests/backtest_helpers.world()."""

import math
import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from stockscreener.backtest.history import SecurityInputs
from stockscreener.markets import Market, session_close_utc, sessions
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.pipeline import Context
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.pit import TORONTO, EarningsObs, SecurityRef
from tests.backtest_helpers import (
    BT_END,
    BT_START,
    END_HISTORY,
    START_HISTORY,
    World,
    _news,
    fx_frame,
    walk_bars,
    world,
)


def big_world(n_us: int = 12) -> World:
    base = world()
    inputs: list[SecurityInputs] = []
    refs = [SecurityRef(i + 1, f"U{i}", "US", "USD") for i in range(n_us)] + [
        SecurityRef(n_us + 1, "T0", "TSX", "CAD"),
        SecurityRef(n_us + 2, "T1", "TSX", "CAD"),
    ]
    for k, ref in enumerate(refs):
        bars = walk_bars(
            Market(ref.market),
            START_HISTORY,
            END_HISTORY,
            seed=31 + k,
            drift=0.0012 - 0.0002 * (k % 9),
        )
        rnd = random.Random(200 + k)  # noqa: S311
        news = [
            _news(
                1000 * ref.id + i,
                session_close_utc(ref.market, d) - timedelta(hours=rnd.randint(1, 30)),
                rnd.uniform(-0.8, 0.9),
            )
            for i, d in enumerate(
                sessions(ref.market, BT_START - timedelta(days=60), END_HISTORY)[::6]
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
            SecurityInputs(
                ref=ref,
                sector=("Tech", "Banks", "Energy")[k % 3],
                bars=bars,
                news=news,
                earnings=earnings,
            )
        )
    membership: dict[int, list[tuple[date, date | None]] | None] = {r.id: None for r in refs}
    membership[3] = [(date(2023, 6, 1), None)]  # joins the index mid-way
    return World(inputs, base.benchmarks, base.fx, membership)


def context(w: World, current: ModelConfig, spec: OptimizerSpec | None = None) -> Context:
    spec = spec or OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
    )
    return Context(
        spec=spec,
        current=current,
        suggested=None,
        start=BT_START,
        end=BT_END,
        markets={"US", "TSX"},
        membership=w.membership,
        benchmarks=w.benchmarks,
        fx_frame=fx_frame(w.fx),
        fx_obs=w.fx,
    )


__all__ = ["big_world", "context", "math", "replace"]
