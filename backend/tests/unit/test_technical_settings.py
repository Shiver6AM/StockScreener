"""Indicator settings (R10b): defaults unchanged, and each setting changes only the
signals AFFECTS lists (the deep search relies on that)."""

from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from stockscreener.markets import Market
from stockscreener.scoring.config import ModelConfig, swing_default
from stockscreener.technicals.settings import (
    AFFECTS,
    DEFAULT_SETTINGS,
    FIELDS,
    TechnicalSettings,
    describe,
)
from stockscreener.technicals.signals import signal_frame
from tests.backtest_helpers import walk_bars
from tests.helpers import fixture_bars

OTHER = {
    "rsi_period": {"rsi_period": 7},
    "macd": {"macd_fast": 8, "macd_slow": 17, "macd_signal": 5},
    "stoch_period": {"stoch_period": 5},
    "roc_period": {"roc_period": 60},
    "bb_period": {"bb_period": 50},
    "cmf_period": {"cmf_period": 40},
    "obv_period": {"obv_period": 60},
    "rs_period": {"rs_period": 126},
    "sma_long": {"sma_long": 150},
    "range_window": {"range_window": 126},
    "breakout_window": {"breakout_window": 10},
    "gap_pct": {"gap_pct": 0.01},
    "volume_spike": {"volume_spike": 2.0},
}


@pytest.fixture(scope="module")
def bars() -> tuple[pl.DataFrame, pl.DataFrame]:
    stock = walk_bars(Market.US, date(2012, 1, 3), date(2016, 12, 30), seed=9, drift=0.0004)
    # walk_bars' volume is nearly flat: add some spikes
    spikes = [4.0 if i % 37 == 0 else 2.6 if i % 23 == 0 else 1.0 for i in range(stock.height)]
    stock = stock.with_columns((pl.col("volume") * pl.Series(spikes)).cast(stock.schema["volume"]))
    bench = walk_bars(Market.US, date(2012, 1, 3), date(2016, 12, 30), seed=1, drift=0.0003)
    return stock, bench


def _by_type(df: pl.DataFrame) -> dict[str, pl.DataFrame]:
    return {
        str(k[0]): g.drop("signal_type").sort("date")
        for k, g in df.group_by("signal_type", maintain_order=True)
    }


def test_every_setting_is_covered() -> None:
    assert set(OTHER) == set(AFFECTS) == set(FIELDS)
    covered = {f for fs in FIELDS.values() for f in fs}
    assert covered == set(TechnicalSettings.model_fields)
    rows = describe()  # the model editor's form
    assert [r["key"] for r in rows] == list(TechnicalSettings.model_fields)
    assert all(r["min"] <= r["default"] <= r["max"] for r in rows)


@pytest.mark.parametrize("knob", sorted(AFFECTS))
def test_setting_changes_only_its_signals(
    knob: str, bars: tuple[pl.DataFrame, pl.DataFrame]
) -> None:
    stock, bench = bars
    base = _by_type(signal_frame(stock, bench))
    other = _by_type(signal_frame(stock, bench, DEFAULT_SETTINGS.model_copy(update=OTHER[knob])))
    changed = {
        t
        for t in set(base) | set(other)
        if t not in base or t not in other or not base[t].equals(other[t])
    }
    assert changed, f"{knob} changed nothing"
    assert changed <= set(AFFECTS[knob]), changed - set(AFFECTS[knob])


def test_defaults_match_the_stored_signals() -> None:
    a = signal_frame(fixture_bars("AAPL"), fixture_bars("SPY"))
    b = signal_frame(fixture_bars("AAPL"), fixture_bars("SPY"), TechnicalSettings())
    assert_frame_equal(a, b)
    assert DEFAULT_SETTINGS.is_default() and DEFAULT_SETTINGS.changes() == {}


def test_settings_validate_and_live_in_the_model() -> None:
    with pytest.raises(ValueError):
        TechnicalSettings(macd_fast=30, macd_slow=26)
    with pytest.raises(ValueError):
        TechnicalSettings(sma_long=40)
    cfg = swing_default()
    assert cfg.technicals == DEFAULT_SETTINGS
    old = cfg.model_dump()
    old.pop("technicals")  # versions saved before R10b
    assert ModelConfig.model_validate(old).technicals == DEFAULT_SETTINGS
    moved = cfg.model_copy(update={"technicals": TechnicalSettings(rsi_period=7)})
    assert ModelConfig.model_validate(moved.model_dump()).technicals.rsi_period == 7
    assert moved.technicals.changes() == {"rsi_period": 7}
