"""Look-ahead-bias suite for the research dataset (CLAUDE.md rule 1).

Every feature in a dataset row must be what was known at that session's close; only the
labels (`fwd*`: returns after the row's date) may look ahead, by design. Changing everything
published after a cut-off must leave every feature of earlier rows exactly the same, and a
label may only change if its window reaches past the cut-off.
"""

from datetime import date

import polars as pl
import pytest

from stockscreener.backtest.history import price_series
from stockscreener.markets import Market, sessions
from stockscreener.research.config import HORIZONS
from stockscreener.research.dataset import (
    benchmark_frame,
    finish,
    forward_returns,
    fwd_col,
    sample_days,
    security_rows,
)
from stockscreener.scoring.config import long_term_default, swing_default
from tests.backtest_helpers import BT_END, BT_START, World, fx_frame, perturbed, world

CUTS = [date(2023, 5, 17), date(2024, 1, 10)]


def _dataset(w: World, cfg) -> pl.DataFrame:  # type: ignore[no-untyped-def]
    frames = []
    for inp in w.inputs:
        days = sample_days(inp.ref.market, BT_START, BT_END, 3)
        rows = security_rows(
            inp,
            w.benchmarks[inp.ref.market],
            fx_frame(w.fx),
            w.fx,
            days,
            cfg,
            w.membership.get(inp.ref.id),
        )
        frames.append(pl.from_dicts(rows, infer_schema_length=None))
    benches = [benchmark_frame(m, b) for m, b in w.benchmarks.items()]
    return finish(pl.concat(frames, how="diagonal_relaxed"), benches)


def _features(df: pl.DataFrame) -> list[str]:
    return [c for c in df.columns if not c.startswith("fwd")]


@pytest.mark.parametrize("cut", CUTS)
def test_future_data_never_changes_past_features(cut: date) -> None:
    w = world()
    for cfg in (swing_default(), long_term_default()):
        base = _dataset(w, cfg)
        assert base.height > 100
        assert any(c.startswith("sig:news.") for c in base.columns)
        for seed in (1, 2):
            other = _dataset(perturbed(w, cut, seed), cfg)
            a = base.filter(pl.col("date") <= cut)
            b = other.filter(pl.col("date") <= cut)
            assert set(_features(a)) == set(_features(b))
            cols = _features(a)
            assert a.select(cols).equals(b.select(cols)), f"features changed (cut {cut})"


def test_labels_only_change_when_they_reach_past_the_cut() -> None:
    cut = CUTS[0]
    w = world()
    a = _dataset(w, swing_default())
    b = _dataset(perturbed(w, cut, 1), swing_default())
    days = sessions(Market.US, BT_START, BT_END)
    for h in HORIZONS:
        # the label sells at the close h sessions later: fully known at the cut if that is <= cut
        safe = {d for i, d in enumerate(days) if i + h < len(days) and days[i + h] <= cut}
        col = fwd_col(h)
        ka = a.filter(pl.col("date").is_in(safe) & (pl.col("market") == "US")).select(
            "date", "security_id", col
        )
        kb = b.filter(pl.col("date").is_in(safe) & (pl.col("market") == "US")).select(
            "date", "security_id", col
        )
        assert ka.equals(kb)


def test_labels_buy_at_the_next_open() -> None:
    w = world()
    p = price_series(w.inputs[0].bars)
    i = 10
    got = forward_returns(p, i, (5,))
    assert got[fwd_col(5)] == pytest.approx(float(p.close[i + 5]) / float(p.open[i + 1]) - 1)
    assert forward_returns(p, len(p.dates) - 3, (5,))[fwd_col(5)] is None
