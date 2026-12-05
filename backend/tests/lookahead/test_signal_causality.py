"""Backtests recompute signals from the full price and filing history. That is only safe if
every signal for day D comes out the same when everything after D is cut off: these tests
compute each signal both ways and require identical results."""

from datetime import date, datetime

import polars as pl
import pytest

from stockscreener.fundamentals.facts import extract_facts
from stockscreener.fundamentals.signals import daily_panel, fundamental_signal_frame
from stockscreener.markets import Market, session_close_utc
from stockscreener.providers.sec import parse_filings
from stockscreener.technicals.settings import DEFAULT_SETTINGS, TechnicalSettings
from stockscreener.technicals.signals import signal_frame
from tests.backtest_helpers import walk_bars
from tests.helpers import fixture_bars
from tests.unit.test_fundamentals import _load

CUTS = [date(2020, 3, 16), date(2020, 9, 1), date(2021, 5, 3)]


def _same(full: pl.DataFrame, cut_frame: pl.DataFrame, cut: date) -> None:
    a = full.filter(pl.col("date") <= cut).select("signal_type", "date", "score")
    b = cut_frame.select("signal_type", "date", "score")
    j = a.join(b, on=["signal_type", "date"], how="full", suffix="_cut")
    bad = j.filter(
        pl.col("score").is_null()
        | pl.col("score_cut").is_null()
        | ((pl.col("score") - pl.col("score_cut")).abs() > 1e-9)
    )
    assert a.height > 0
    assert bad.is_empty(), bad.head(10)


# R10b: a model's own indicator settings must be just as causal (every setting moved)
OTHER_SETTINGS = TechnicalSettings(
    rsi_period=7,
    macd_fast=8,
    macd_slow=17,
    macd_signal=5,
    stoch_period=5,
    roc_period=60,
    bb_period=50,
    cmf_period=40,
    obv_period=60,
    rs_period=126,
    sma_long=150,
    range_window=126,
    breakout_window=10,
    gap_pct=0.01,
    volume_spike=2.0,
)


@pytest.mark.parametrize("settings", [DEFAULT_SETTINGS, OTHER_SETTINGS], ids=["default", "other"])
@pytest.mark.parametrize("name", ["AAPL", "RY_TO"])
def test_technical_signals_never_use_later_prices(name: str, settings: TechnicalSettings) -> None:
    bars, bench = fixture_bars(name), fixture_bars("SPY")
    full = signal_frame(bars, bench, settings)
    for cut in CUTS:
        truncated = signal_frame(
            bars.filter(pl.col("date") <= cut), bench.filter(pl.col("date") <= cut), settings
        )
        _same(full, truncated, cut)


def _acme_facts():  # type: ignore[no-untyped-def]
    filings = parse_filings(_load("sec_submissions_acme.json"))
    accepted = {f.accession: f.accepted_at for f in filings if f.accepted_at}
    return extract_facts(_load("sec_companyfacts_acme.json"), accepted)


def _trades() -> pl.DataFrame:
    rows = [
        (date(2024, 3, 4), datetime(2024, 3, 6, 21, 30), "A. Smith", "P", 5000.0, 20.0, False),
        (date(2024, 3, 11), datetime(2024, 3, 12, 22, 0), "B. Jones", "P", 3000.0, 21.0, False),
        (date(2025, 2, 3), datetime(2025, 2, 5, 21, 0), "A. Smith", "S", 9000.0, 30.0, False),
        # R3: a routine trader (every June), and one whose 2023 trade was reported late
        *[
            (date(y, 6, 3), datetime(y, 6, 4, 21, 0), "C. Routine", "P", 1000.0, 20.0, False)
            for y in (2021, 2022, 2023, 2024, 2025)
        ],
        (date(2022, 9, 5), datetime(2022, 9, 6, 21, 0), "D. Late", "P", 800.0, 20.0, False),
        (date(2023, 9, 5), datetime(2024, 10, 1, 21, 0), "D. Late", "P", 800.0, 20.0, False),
        (date(2021, 9, 6), datetime(2021, 9, 7, 21, 0), "D. Late", "P", 800.0, 20.0, False),
        (date(2024, 9, 4), datetime(2024, 9, 5, 21, 0), "D. Late", "P", 900.0, 20.0, False),
    ]
    return pl.DataFrame(
        rows,
        schema={
            "transaction_date": pl.Date,
            "available_at": pl.Datetime("us", "UTC"),
            "insider_name": pl.String,
            "code": pl.String,
            "shares": pl.Float64,
            "price": pl.Float64,
            "planned_10b5_1": pl.Boolean,
        },
        orient="row",
    )


@pytest.mark.parametrize("currency", ["USD", "CAD"])
def test_fundamental_signals_never_use_later_filings_prices_or_fx(currency: str) -> None:
    facts = _acme_facts()
    market = Market.US if currency == "USD" else Market.TSX
    bars = walk_bars(market, date(2023, 1, 3), date(2025, 12, 31), seed=3)
    trades = _trades()
    fx = pl.DataFrame(
        {
            "date": bars.get_column("date"),
            "rate": [1.3 + 0.001 * (i % 50) for i in range(bars.height)],
        },
        schema={"date": pl.Date, "rate": pl.Float64},
    )

    def frame(facts, bars, trades, fx):  # type: ignore[no-untyped-def]
        daily = daily_panel(facts, bars, trades, fx, market, currency, "Industrials")
        return fundamental_signal_frame(daily)

    full = frame(facts, bars, trades, fx)
    assert full.height > 0
    for cut in [date(2024, 5, 1), date(2024, 11, 5), date(2025, 8, 4), date(2025, 11, 3)]:
        close = session_close_utc(market, cut)
        truncated = frame(
            [f for f in facts if f.available_at <= close],
            bars.filter(pl.col("date") <= cut),
            trades.filter(pl.col("available_at") <= close),
            # a rate dated `cut` is published at 17:00, after the close: not usable yet
            fx.filter(pl.col("date") < cut),
        )
        _same(full, truncated, cut)


def test_sector_ranks_never_use_later_readings() -> None:
    """Valuation vs sector peers (R3): a day's rank depends only on that day's readings, so
    cutting off later days (or changing them) leaves earlier ranks unchanged."""
    import random

    from stockscreener.fundamentals.sector import PANEL_SCHEMA, sector_value_ranks

    rnd = random.Random(5)  # noqa: S311 - test data
    days = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)]
    rows = [
        (sid, "Energy" if sid < 8 else "Utilities", d, rnd.uniform(-5, 40), rnd.uniform(0.5, 9))
        for sid in range(1, 14)
        for d in days
    ]
    panel = pl.DataFrame(rows, schema=PANEL_SCHEMA, orient="row")
    full = sector_value_ranks(panel)
    cut = days[1]
    later = panel.filter(pl.col("date") > cut).with_columns(pl.col("pe") * 3)
    changed = sector_value_ranks(pl.concat([panel.filter(pl.col("date") <= cut), later]))
    a = full.filter(pl.col("date") <= cut)
    b = changed.filter(pl.col("date") <= cut)
    assert a.height > 0 and a.equals(b)
