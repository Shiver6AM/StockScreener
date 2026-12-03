"""R1: parsing Yahoo analyst data (frames shaped like yfinance 1.x output) and the rule that
re-downloads price history when PRICE_HISTORY_YEARS grows."""

from datetime import date

import pandas as pd

from stockscreener.db.models import Security
from stockscreener.ingestion.prices import needs_longer_history
from stockscreener.providers.bankofcanada import NOON_SERIES, parse_observations
from stockscreener.providers.yahoo_fundamentals import (
    parse_analyst_snapshot,
    parse_estimates,
    parse_recommendations,
)

PERIODS = ["0q", "+1q", "0y", "+1y"]


def _frame(cols: dict[str, list[object]]) -> pd.DataFrame:
    return pd.DataFrame(cols, index=pd.Index(PERIODS, name="period"))


EARN = _frame(
    {
        "avg": [1.5, 1.7, 6.8, 7.4],
        "low": [1.4, 1.5, 6.5, 6.9],
        "high": [1.6, 1.9, 7.1, 8.0],
        "yearAgoEps": [1.3, 1.5, 6.1, 6.8],
        "numberOfAnalysts": [28, 27, 40, 38],
        "growth": [0.15, 0.13, 0.11, 0.09],
        "currency": ["USD"] * 4,
        "methodology": ["normalized"] * 4,
    }
)
REV = _frame(
    {
        "avg": [9.0e10, 9.5e10, 3.9e11, 4.1e11],
        "numberOfAnalysts": [25, 24, 39, 37],
        "growth": [0.05, 0.06, 0.04, 0.05],
        "currency": ["USD"] * 4,
    }
)
TREND = _frame(
    {
        "current": [1.5, 1.7, 6.8, 7.4],
        "7daysAgo": [1.5, 1.7, 6.75, 7.3],
        "30daysAgo": [1.45, 1.66, 6.7, 7.2],
        "60daysAgo": [1.44, 1.65, 6.6, 7.1],
        "90daysAgo": [1.4, 1.6, 6.5, 7.0],
        "currency": ["USD"] * 4,
    }
)
REVISIONS = _frame(
    {
        "upLast7days": [2, 1, 3, 2],
        "upLast30days": [5, 4, 9, 7],
        "downLast30days": [1, 0, 2, 1],
        "downLast7Days": [0, 0, float("nan"), 0],
        "currency": ["USD"] * 4,
    }
)
RECS = pd.DataFrame(
    {
        "period": ["0m", "-1m", "-2m", "-3m"],
        "strongBuy": [7, 7, 6, 6],
        "buy": [21, 20, 20, 19],
        "hold": [14, 15, 15, 16],
        "sell": [1, 1, 2, 2],
        "strongSell": [2, 2, 2, 2],
    }
)
INFO = {
    "currency": "USD",
    "recommendationMean": 2.1,
    "numberOfAnalystOpinions": 41,
    "targetMeanPrice": 250.5,
    "targetMedianPrice": 255.0,
    "targetHighPrice": 300.0,
    "targetLowPrice": 180.0,
    "sharesShort": 120_000_000,
    "sharesShortPriorMonth": 110_000_000,
    "dateShortInterest": 1_763_078_400,  # 2025-11-14 00:00 UTC
    "shortRatio": 2.3,
    "shortPercentOfFloat": 0.0081,
    "sharesPercentSharesOut": 0.008,
    "floatShares": 14.8e9,
    "mostRecentQuarter": 1_758_931_200,  # 2025-09-27
    "nextFiscalYearEnd": 1_790_467_200,  # 2026-09-27
}


def test_estimates_combine_all_four_frames_per_period() -> None:
    rows = parse_estimates(EARN, REV, TREND, REVISIONS)
    assert [r.period for r in rows] == PERIODS
    y = rows[2]
    assert (y.eps_avg, y.eps_analysts, y.eps_year_ago) == (6.8, 40, 6.1)
    assert (y.revenue_avg, y.revenue_analysts, y.revenue_low) == (3.9e11, 39, None)
    assert (y.eps_current, y.eps_7d_ago, y.eps_90d_ago) == (6.8, 6.75, 6.5)
    assert (y.up_7d, y.up_30d, y.down_7d, y.down_30d) == (3, 9, None, 2)  # NaN -> None
    assert y.currency == "USD"
    assert isinstance(y.eps_analysts, int)


def test_estimates_tolerate_missing_frames_and_periods() -> None:
    assert parse_estimates(None, None, None, None) == []
    assert parse_estimates(pd.DataFrame(), pd.DataFrame(), None, None) == []
    only_trend = parse_estimates(None, None, TREND.iloc[:2], None)
    assert [r.period for r in only_trend] == ["0q", "+1q"]
    assert only_trend[0].eps_avg is None and only_trend[0].eps_30d_ago == 1.45
    # a period with only a currency and no numbers is dropped
    blank = _frame({"currency": ["USD"] * 4})
    assert parse_estimates(blank, None, None, None) == []


def test_recommendations_take_the_current_month() -> None:
    assert parse_recommendations(RECS) == {
        "strong_buy": 7,
        "buy": 21,
        "hold": 14,
        "sell": 1,
        "strong_sell": 2,
    }
    # period as the index also works; no current month -> blanks
    assert parse_recommendations(RECS.set_index("period"))["buy"] == 21
    assert parse_recommendations(RECS.iloc[1:])["buy"] is None
    assert parse_recommendations(None)["hold"] is None


def test_snapshot_reads_targets_and_short_interest_from_info() -> None:
    snap = parse_analyst_snapshot(INFO, parse_estimates(EARN, REV, TREND, REVISIONS), RECS)
    assert (snap.target_mean, snap.target_low, snap.quote_currency) == (250.5, 180.0, "USD")
    assert (snap.analysts, snap.recommendation_mean, snap.strong_buy) == (41, 2.1, 7)
    assert snap.shares_short == 120_000_000 and snap.short_ratio == 2.3
    assert snap.short_date == date(2025, 11, 14)
    assert snap.most_recent_quarter == date(2025, 9, 27)
    assert snap.next_fiscal_year_end == date(2026, 9, 27)
    assert not snap.is_empty()


def test_snapshot_of_nothing_is_empty() -> None:
    # yfinance hides blocked requests and returns empty data: that must not look like data
    assert parse_analyst_snapshot({}, [], pd.DataFrame()).is_empty()
    assert parse_analyst_snapshot(None, [], None).is_empty()
    assert parse_analyst_snapshot({"currency": "CAD", "shortRatio": "n/a"}, [], None).is_empty()
    assert not parse_analyst_snapshot({"shortRatio": 1.2}, [], None).is_empty()


def _sec(history_from: date | None) -> Security:
    return Security(symbol="X", market="US", history_from=history_from)


def test_history_is_refetched_once_when_the_setting_reaches_further_back() -> None:
    target = date(2006, 12, 1)
    assert not needs_longer_history(_sec(None), has_bars=False, backfill_start=target)
    assert needs_longer_history(_sec(None), has_bars=True, backfill_start=target)
    assert needs_longer_history(_sec(date(2016, 12, 1)), True, target)  # 10y -> 20y
    assert not needs_longer_history(_sec(date(2006, 12, 20)), True, target)  # within slack
    assert not needs_longer_history(_sec(target), True, target)  # already asked (young stock)
    assert not needs_longer_history(_sec(date(2000, 1, 1)), True, target)  # lowered setting


def test_bank_of_canada_noon_series_parse() -> None:
    payload = {
        "observations": [
            {"d": "2007-05-01", NOON_SERIES: {"v": "1.1089"}},
            {"d": "2007-05-02", NOON_SERIES: {"v": ""}},
            {"d": "2007-05-03", "FXUSDCAD": {"v": "1.5"}},
        ]
    }
    df = parse_observations(payload, NOON_SERIES)
    assert df.get_column("date").to_list() == [date(2007, 5, 1)]
    assert df.get_column("rate").to_list() == [1.1089]
