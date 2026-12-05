"""R3 signals (docs/MODEL_OPTIMIZATION.md §2): 12-1 momentum, 1-month reversal, gross
profitability, valuation vs sector peers, insider buying without routine traders; and saved
models keeping their scores when new signals arrive."""

from datetime import date, datetime

import polars as pl
import pytest

from stockscreener.fundamentals.metrics import add_derived, blank_for_financials
from stockscreener.fundamentals.sector import (
    MIN_PEERS,
    PANEL_SCHEMA,
    sector_key,
    sector_value_ranks,
)
from stockscreener.fundamentals.signals import (
    fundamental_signal_frame,
    insider_daily_ratio,
    mark_routine,
)
from stockscreener.markets import Market
from stockscreener.prices import with_adjusted_close
from stockscreener.scoring.catalog import catalog_by_type
from stockscreener.scoring.config import (
    SCHEMA_VERSION,
    ModelConfig,
    long_term_default,
    swing_default,
)
from stockscreener.technicals.indicators import compute_indicators
from stockscreener.technicals.signals import signal_frame
from tests.helpers import synthetic_bars

TRADE_SCHEMA = {
    "transaction_date": pl.Date,
    "available_at": pl.Datetime("us", "UTC"),
    "insider_name": pl.String,
    "code": pl.String,
    "shares": pl.Float64,
    "price": pl.Float64,
    "planned_10b5_1": pl.Boolean,
}


def test_momentum_and_reversal_readings() -> None:
    prices = [100.0 * 1.001**i for i in range(300)]  # steady 0.1% a day
    bars = synthetic_bars(Market.US, date(2020, 1, 2), date(2021, 6, 30), prices)
    ind = compute_indicators(with_adjusted_close(bars), None)
    last = ind.row(-1, named=True)
    assert last["ret_12_1"] == pytest.approx((1.001**231 - 1) * 100)
    assert last["ret_21"] == pytest.approx((1.001**21 - 1) * 100)
    assert ind.get_column("ret_12_1").head(252).null_count() == 252  # needs a year
    sig = signal_frame(bars, None)
    mom = sig.filter(pl.col("signal_type") == "longmom.ret_12_1").get_column("score")
    rev = sig.filter(pl.col("signal_type") == "reversal.ret_21").get_column("score")
    assert mom[-1] == pytest.approx(min(1.0, (1.001**231 - 1) * 100 / 40))
    assert rev[-1] < 0  # a rising month scores against a bounce


def test_gross_profitability() -> None:
    snaps = pl.DataFrame(
        {
            "revenue_ttm": [100.0, 100.0],
            "revenue_prev_ttm": [90.0, 90.0],
            "gross_profit_ttm": [40.0, -5.0],
            "total_assets": [100.0, 100.0],
        }
    )
    cols = ["net_income_ttm", "net_income_prev_ttm", "revenue_q", "revenue_q_prev"]
    cols += ["net_income_q", "net_income_q_prev", "operating_income_ttm", "equity"]
    cols += ["equity_prev", "debt", "ocf_ttm", "capex_ttm"]
    snaps = snaps.with_columns([pl.lit(None, dtype=pl.Float64).alias(c) for c in cols])
    d = add_derived(snaps)
    assert d.get_column("gross_profitability").to_list() == [0.4, -0.05]
    daily = d.with_columns(
        pl.Series("date", [date(2024, 1, 2), date(2024, 1, 3)]),
        pl.lit(None, dtype=pl.Float64).alias("pe"),
        pl.lit(None, dtype=pl.Float64).alias("ps"),
        pl.lit(None, dtype=pl.Float64).alias("fcf_yield"),
    )
    sig = fundamental_signal_frame(daily).filter(
        pl.col("signal_type") == "fundamental.gross_profitability"
    )
    assert sig.get_column("score").to_list() == pytest.approx([1.0, -0.8])
    banks = blank_for_financials(d, "Financials")
    assert banks.get_column("gross_profitability").null_count() == 2


def _trades(rows: list[tuple[date, datetime, str, str, float]]) -> pl.DataFrame:
    return pl.DataFrame(
        [(d, at, who, code, sh, 10.0, False) for d, at, who, code, sh in rows],
        schema=TRADE_SCHEMA,
        orient="row",
    )


def test_routine_traders_are_left_out() -> None:
    at = lambda y, m, d: datetime(y, m, d, 21, 0)  # noqa: E731
    t = _trades(
        [
            *[(date(y, 3, 5), at(y, 3, 6), "Routine", "P", 100.0) for y in (2021, 2022, 2023)],
            (date(2024, 3, 4), at(2024, 3, 5), "Routine", "P", 100.0),  # 4th March in a row
            (date(2024, 3, 4), at(2024, 3, 5), "Fresh", "P", 500.0),  # no history: opportunistic
            # traded in March 2021-2022, but the 2023 trade was reported only in 2025
            (date(2021, 3, 1), at(2021, 3, 2), "Late", "P", 50.0),
            (date(2022, 3, 1), at(2022, 3, 2), "Late", "P", 50.0),
            (date(2023, 3, 1), at(2025, 1, 6), "Late", "P", 50.0),
            (date(2024, 3, 1), at(2024, 3, 4), "Late", "P", 70.0),
        ]
    )
    flags = dict(
        zip(
            [
                f"{n}{d.year}"
                for n, d in mark_routine(t).select("insider_name", "transaction_date").iter_rows()
            ],
            mark_routine(t).get_column("routine").to_list(),
            strict=True,
        )
    )
    assert flags["Routine2024"] and not flags["Routine2023"]
    assert not flags["Fresh2024"]
    assert not flags["Late2024"]  # the 2023 trade wasn't public yet in March 2024
    daily = pl.DataFrame(
        {
            "date": [date(2024, 3, 8)],
            "close_utc": [datetime(2024, 3, 8, 21, 0)],
            "market_cap": [1_000_000.0],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC"), "market_cap": pl.Float64},
    )
    r = insider_daily_ratio(t, daily).row(0, named=True)
    assert r["insider_net_ratio"] == pytest.approx((100 + 500 + 70) * 10 / 1e6)
    assert r["insider_opp_ratio"] == pytest.approx((500 + 70) * 10 / 1e6)


def test_sector_ranks() -> None:
    assert sector_key("Technology") == "Information Technology"
    assert sector_key(" Energy ") == "Energy" and sector_key("") is None
    d = date(2024, 1, 2)
    rows = [(i, "Tech", d, 10.0 * i, float(i)) for i in range(1, 7)]
    rows += [(7, "Tech", d, -3.0, 3.0)]  # loss-making: ranked on sales yield only
    rows += [(8, "Banks", d, 10.0, 2.0)]  # alone in its sector: no rank
    rows += [(9, None, d, 10.0, 2.0)]  # no sector: no rank
    out = sector_value_ranks(pl.DataFrame(rows, schema=PANEL_SCHEMA, orient="row"))
    by = {r["security_id"]: r for r in out.iter_rows(named=True)}
    assert set(by) == set(range(1, 8))
    assert by[1]["score"] == 1.0 and by[6]["score"] == -1.0  # cheapest / dearest
    assert by[7]["value"] == pytest.approx(3.5 / 6)  # sales yield 1/3, tied 4th-5th of 7
    assert MIN_PEERS == 5
    small = [(i, "Tech", d, 10.0 * i, float(i)) for i in range(1, MIN_PEERS)]
    assert sector_value_ranks(pl.DataFrame(small, schema=PANEL_SCHEMA, orient="row")).is_empty()


NEW = [k for k, e in catalog_by_type().items() if e.added_in == 2]


def test_saved_models_keep_scoring_as_before() -> None:
    assert sorted(NEW) == [
        "fundamental.gross_profitability",
        "fundamental.value_vs_sector",
        "insider.opportunistic_90d",
        "longmom.ret_12_1",
        "reversal.ret_21",
    ]
    # a config as stored before R3 (version 1, no new groups, quality group not listed)
    old = {
        "schema_version": 1,
        "categories": {
            "technical": {"weight": 1, "groups": {"trend": {"weight": 1}}},
            "fundamental": {"weight": 1, "groups": {"insiders": {"weight": 1}}},
        },
    }
    cfg = ModelConfig.model_validate(old)
    assert cfg.schema_version == SCHEMA_VERSION
    assert cfg.group("technical", "longmom").weight == 0
    assert cfg.group("technical", "reversal").weight == 0
    assert cfg.group("fundamental", "insiders").signal_weight("insider.opportunistic_90d") == 0
    assert cfg.group("fundamental", "insiders").signal_weight("insider.net_buying_90d") == 1
    q = cfg.group("fundamental", "quality")
    assert q.weight == 1 and q.signal_weight("fundamental.gross_profitability") == 0
    assert q.signal_weight("fundamental.roe") == 1
    # a config without a version predates versions
    no_version = {k: v for k, v in old.items() if k != "schema_version"}
    assert ModelConfig.model_validate(no_version).group("technical", "longmom").weight == 0
    # reloading the upgraded config changes nothing
    again = ModelConfig.model_validate(cfg.model_dump(mode="json"))
    assert again == cfg
    # a current-version config: new signals join like any signal
    new = ModelConfig.model_validate({**old, "schema_version": SCHEMA_VERSION})
    assert new.group("technical", "longmom").weight == 1


def test_default_profiles_use_the_new_signals() -> None:
    lt, sw = long_term_default(), swing_default()
    assert lt.schema_version == sw.schema_version == SCHEMA_VERSION
    assert lt.group("technical", "longmom").weight > 0
    assert lt.group("technical", "reversal").weight == 0
    assert lt.group("fundamental", "valuation").signal_weight("fundamental.value_vs_sector") > 1
    assert sw.group("technical", "reversal").weight > 0
