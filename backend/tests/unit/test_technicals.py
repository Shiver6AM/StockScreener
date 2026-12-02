from datetime import date

import numpy as np
import polars as pl
import pytest

from stockscreener.markets import Market
from stockscreener.prices import with_adjusted_close
from stockscreener.technicals.indicators import INDICATORS, compute_indicators
from stockscreener.technicals.patterns import detect_events, hit_rates
from stockscreener.technicals.signals import CONTINUOUS, continuous_signals, event_signals

from ..helpers import fixture_bars, synthetic_bars, yf_fixture


@pytest.fixture(scope="module")
def aapl() -> pl.DataFrame:
    return with_adjusted_close(fixture_bars("AAPL"))


@pytest.fixture(scope="module")
def spy() -> pl.DataFrame:
    return with_adjusted_close(fixture_bars("SPY"))


def test_adjusted_close_matches_yahoo_up_to_scale(aapl: pl.DataFrame) -> None:
    # Yahoo's Adj Close also includes dividends paid after the fixture window, so the two
    # series differ by a constant factor. Within the window the ratio must be flat.
    ratio = aapl.get_column("adj_close").to_numpy() / yf_fixture("AAPL")["Adj Close"].to_numpy()
    assert np.ptp(ratio / ratio[-1]) < 0.002


def test_adjusted_close_simple_case() -> None:
    bars = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 1, 5), prices=[100, 100, 98, 99])
    bars = bars.with_columns(
        pl.when(pl.col("date") == date(2024, 1, 4)).then(2.0).otherwise(0.0).alias("dividend")
    )
    adj = with_adjusted_close(bars).get_column("adj_close").to_list()
    assert adj[2:] == [98, 99]  # on/after the ex-date: unchanged
    assert adj[0] == pytest.approx(100 * 0.98)  # before: scaled by (1 - 2/100)


def test_indicators_present_and_sane(aapl: pl.DataFrame, spy: pl.DataFrame) -> None:
    ind = compute_indicators(aapl, spy)
    assert set(INDICATORS) <= set(ind.columns)
    last = ind.row(-1, named=True)
    assert 0 <= last["rsi_14"] <= 100
    assert last["bb_lower"] < last["bb_middle"] < last["bb_upper"]
    assert 0 <= last["range_pos_52w"] <= 1
    assert last["rs_63"] is not None
    # SMA-200 needs 200 bars of warm-up
    assert ind.get_column("sma_200").null_count() == 199


def test_indicators_on_empty_frame() -> None:
    empty = synthetic_bars(Market.US, date(2024, 1, 1), date(2024, 1, 1), prices=[])
    assert compute_indicators(empty).is_empty()


def test_no_lookahead(aapl: pl.DataFrame, spy: pl.DataFrame) -> None:
    """Values on day t must not change when later data is added."""
    cut = 500
    full = compute_indicators(aapl, spy)
    part = compute_indicators(aapl.head(cut), spy)
    t = part.get_column("date")[-1]
    a = full.filter(pl.col("date") == t).select(list(INDICATORS)).row(0)
    b = part.filter(pl.col("date") == t).select(list(INDICATORS)).row(0)
    assert a == pytest.approx(b, nan_ok=True, rel=1e-9)

    sig_full = continuous_signals(full).filter(pl.col("date") <= t)
    sig_part = continuous_signals(part)
    assert sig_full.sort(["date", "signal_type"]).equals(sig_part.sort(["date", "signal_type"]))

    ev_full = detect_events(full).filter(pl.col("date") <= t)
    ev_part = detect_events(part)
    assert ev_full.equals(ev_part)


def _events(prices: list[float], volume: list[int] | None = None) -> pl.DataFrame:
    bars = synthetic_bars(Market.US, date(2020, 1, 1), date(2024, 12, 31), prices=prices)
    if volume:
        bars = bars.with_columns(pl.Series("volume", volume[: bars.height]))
    return detect_events(compute_indicators(bars))


def test_golden_and_death_cross_detected() -> None:
    down = [200 - i * 0.3 for i in range(300)]
    up = [down[-1] + i * 0.6 for i in range(1, 300)]
    ev = _events(down + up)
    golden = ev.filter(pl.col("event") == "golden_cross")
    assert golden.height == 1
    assert golden.get_column("direction").item() == 1
    # and the reverse
    ev2 = _events([100 + i * 0.3 for i in range(300)] + [190 - i * 0.6 for i in range(1, 300)])
    assert ev2.filter(pl.col("event") == "death_cross").height == 1


def test_breakout_gap_and_volume_spike() -> None:
    prices = [100.0] * 60 + [110.0] + [110.0] * 5
    volume = [1000] * 60 + [5000] + [1000] * 5
    ev = _events(prices, volume)
    on_day = ev.filter(pl.col("date") == ev.filter(pl.col("event") == "breakout_20d")["date"][0])
    kinds = set(on_day.get_column("event").to_list())
    assert {"breakout_20d", "gap_up", "volume_spike"} <= kinds
    spike = on_day.filter(pl.col("event") == "volume_spike")
    assert spike.get_column("direction").item() == 1


def test_signal_scores_bounded(aapl: pl.DataFrame, spy: pl.DataFrame) -> None:
    ind = compute_indicators(aapl, spy)
    cont = continuous_signals(ind)
    assert set(cont.get_column("signal_type").unique()) == {s.key for s in CONTINUOUS}
    assert cont.get_column("score").is_between(-1, 1).all()
    ev = event_signals(ind)
    assert ev.get_column("score").is_between(-1, 1).all()
    assert ev.get_column("details").null_count() == 0


def test_hit_rates(aapl: pl.DataFrame) -> None:
    ind = compute_indicators(aapl)
    rates = hit_rates(ind, detect_events(ind), horizon=10)
    assert rates.height > 5
    assert rates.get_column("hit_rate").is_between(0, 1).all()
    assert "candle.doji" not in rates.get_column("event").to_list()  # neutral, excluded


def test_trend_events_have_cooldown() -> None:
    # A steady climb makes new highs every day; only the first in each 10-session run counts.
    prices = [100.0] * 260 + [100.0 + 3 * i for i in range(1, 41)]
    ev = _events(prices)
    highs = ev.filter(pl.col("event") == "new_52w_high").get_column("date").to_list()
    assert len(highs) == 1
    breakouts = ev.filter(pl.col("event") == "breakout_20d")
    assert breakouts.height == 1
