import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import polars as pl
import pytest

from stockscreener.fundamentals.facts import extract_facts
from stockscreener.fundamentals.form4 import parse_form4
from stockscreener.fundamentals.mapping import match_cik, name_similarity
from stockscreener.fundamentals.metrics import (
    add_derived,
    daily_metrics,
    own_history_percentile,
    snapshots,
)
from stockscreener.fundamentals.signals import (
    cluster_buy_events,
    fundamental_signal_frame,
    insider_daily_ratio,
)
from stockscreener.markets import Market
from stockscreener.providers.sec import (
    accepted_time,
    form4_xml_document,
    parse_filings,
    parse_tickers,
)
from stockscreener.providers.yahoo_fundamentals import (
    INCOME_ROWS,
    parse_calendar,
    parse_earnings_history,
    statement_facts,
)

from ..helpers import FIXTURES

ET = ZoneInfo("America/New_York")


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(scope="module")
def acme_facts():  # type: ignore[no-untyped-def]
    filings = parse_filings(_load("sec_submissions_acme.json"))
    accepted = {f.accession: f.accepted_at for f in filings if f.accepted_at}
    return extract_facts(_load("sec_companyfacts_acme.json"), accepted)


def _q(facts, metric: str, end: date):  # type: ignore[no-untyped-def]
    return sorted(
        (f for f in facts if f.metric == metric and f.period_type == "Q" and f.period_end == end),
        key=lambda f: f.available_at,
    )


def test_filings_and_acceptance_times() -> None:
    filings = parse_filings(_load("sec_submissions_acme.json"))
    q3 = next(f for f in filings if f.accession == "0000999999-25-000004")
    assert q3.form == "10-Q" and q3.filing_date == date(2025, 11, 3)
    # 16:05 Eastern -> 21:05 UTC (EST): read conservatively as Eastern time
    assert q3.accepted_at == datetime(2025, 11, 3, 21, 5, tzinfo=UTC)
    assert accepted_time(None) is None
    assert form4_xml_document("xslF345X05/form4-buy1.xml") == "form4-buy1.xml"


def test_quarters_derived_and_timed(acme_facts) -> None:  # type: ignore[no-untyped-def]
    # Q4 2024 = FY 460 - 9M 330, published with the 10-K
    q4 = _q(acme_facts, "revenue", date(2024, 12, 31))
    assert [f.value for f in q4] == [130e6]
    assert q4[0].available_at == datetime(2025, 2, 14, 7, 30, tzinfo=ET).astimezone(UTC)
    # Q4 2023 = FY 400 - (90 + 95 + 100), from standalone quarters (older concept name)
    assert [f.value for f in _q(acme_facts, "revenue", date(2023, 12, 31))] == [115e6]
    # Operating cash flow is reported year-to-date only: quarters are differences
    ocf = {
        e: _q(acme_facts, "operating_cash_flow", e)[0].value
        for e in (date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30))
    }
    assert ocf == {date(2025, 3, 31): 35e6, date(2025, 6, 30): 40e6, date(2025, 9, 30): 45e6}


def test_restatement_kept_as_new_version(acme_facts) -> None:  # type: ignore[no-untyped-def]
    q2 = _q(acme_facts, "revenue", date(2024, 6, 30))
    assert [f.value for f in q2] == [110e6, 112e6]  # original, then restated a year later
    # repeated identical comparatives don't create versions
    assert len(_q(acme_facts, "revenue", date(2024, 3, 31))) == 1
    # a stray EUR-denominated value is ignored (reporting currency is USD)
    assert all(f.unit == "USD" for f in acme_facts if f.metric == "revenue")


def test_instants_and_shares(acme_facts) -> None:  # type: ignore[no-untyped-def]
    eq = [f for f in acme_facts if f.metric == "equity"]
    assert {f.period_type for f in eq} == {"I"}
    assert max(f.period_end for f in eq) == date(2025, 9, 30)
    assert any(f.metric == "shares_outstanding" for f in acme_facts)


def test_snapshots_point_in_time(acme_facts) -> None:  # type: ignore[no-untyped-def]
    snaps = add_derived(snapshots(acme_facts))
    latest = snaps.row(-1, named=True)
    assert latest["period_end"] == date(2025, 9, 30) and latest["basis"] == "TTM"
    assert latest["revenue_ttm"] == pytest.approx(545e6)  # 130 + 125 + 140 + 150
    # prior-year TTM uses the restated Q2 2024 (known by now): 115 + 100 + 112 + 120
    assert latest["revenue_prev_ttm"] == pytest.approx(447e6)
    assert latest["revenue_growth"] == pytest.approx(545 / 447 - 1)
    assert latest["roe"] == pytest.approx(109e6 / ((490e6 + 430e6) / 2))
    assert latest["fcf_ttm"] == pytest.approx(160e6 - 40e6)
    # As of the Q1 2025 filing, the restatement wasn't public yet: 125 + 130 + 120 + 110
    as_of_q1 = snaps.filter(pl.col("period_end") == date(2025, 3, 31)).row(0, named=True)
    assert as_of_q1["revenue_ttm"] == pytest.approx(485e6)


def test_daily_valuation_respects_publication_time(acme_facts) -> None:  # type: ignore[no-untyped-def]
    days = [date(2025, 11, 3), date(2025, 11, 4)]
    bars = pl.DataFrame({"date": days, "close": [50.0, 50.0]})
    close = pl.DataFrame(
        {
            "date": days,
            "close_utc": [
                datetime(2025, 11, 3, 21, 0, tzinfo=UTC),
                datetime(2025, 11, 4, 21, 0, tzinfo=UTC),
            ],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC")},
    )
    daily = daily_metrics(bars, snapshots(acme_facts), close, "USD", None)
    d3, d4 = daily.row(0, named=True), daily.row(1, named=True)
    # Q3 filing accepted 16:05 ET, after the 16:00 close: first used on Nov 4
    assert d3["period_end"] == date(2025, 6, 30)
    assert d4["period_end"] == date(2025, 9, 30)
    assert d4["market_cap"] == pytest.approx(50 * 10e6)
    assert d4["pe"] == pytest.approx(500e6 / 109e6)


def test_currency_conversion_for_cad_listing(acme_facts) -> None:  # type: ignore[no-untyped-def]
    day = date(2025, 11, 4)
    bars = pl.DataFrame({"date": [day], "close": [70.0]})
    close = pl.DataFrame(
        {"date": [day], "close_utc": [datetime(2025, 11, 4, 21, tzinfo=UTC)]},
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC")},
    )
    fx = pl.DataFrame({"date": [date(2025, 11, 3)], "rate": [1.40]})
    row = daily_metrics(bars, snapshots(acme_facts), close, "CAD", fx).row(0, named=True)
    assert row["price_report"] == pytest.approx(50.0)  # 70 CAD / 1.40 = 50 USD


def test_own_history_percentile_is_causal() -> None:
    vals = [float(i) for i in range(10)]
    pct = own_history_percentile(vals, window=100, min_history=3)
    assert pct[:3] == [None, None, None]
    assert pct[3] == 1.0  # higher than all 3 previous values
    assert own_history_percentile([5.0, 4.0, 3.0, 2.0], min_history=2)[3] == 0.0


def test_form4_parse() -> None:
    issuer, symbol, trades = parse_form4((FIXTURES / "sec_form4_buy1.xml").read_text())
    assert (issuer, symbol) == ("0000999999", "ACME")
    t = trades[0]
    assert (t.insider_name, t.code, t.acquired, t.shares, t.price) == (
        "Doe Jane",
        "P",
        True,
        10000.0,
        50.0,
    )
    assert t.is_officer and "Chief Executive Officer" in t.role and not t.planned_10b5_1
    _, _, sells = parse_form4((FIXTURES / "sec_form4_sell.xml").read_text())
    assert sells[0].code == "S" and not sells[0].acquired and sells[0].planned_10b5_1


def test_cik_matching() -> None:
    companies = parse_tickers(_load("sec_company_tickers_exchange.json"))
    assert match_cik("BRK.B", Market.US, "Berkshire Hathaway", companies).ticker == "BRK-B"  # type: ignore[union-attr]
    ry = match_cik("RY", Market.TSX, "Royal Bank of Canada", companies)
    assert ry is not None and ry.ticker == "RY"
    # Same ticker, different company: TSX L (Loblaw) must not match NYSE L (Loews)
    assert match_cik("L", Market.TSX, "Loblaw Companies Limited", companies) is None
    # Different ticker, same company: TSX CNR = NYSE CNI; TSX T (Telus) is not AT&T
    assert (
        match_cik("CNR", Market.TSX, "Canadian National Railway Company", companies).ticker == "CNI"
    )  # type: ignore[union-attr]
    assert match_cik("T", Market.TSX, "TELUS Corporation", companies).ticker == "TU"  # type: ignore[union-attr]
    assert name_similarity("Royal Bank of Canada", "ROYAL BANK OF CANADA") == 1.0


def _trades(rows: list[tuple]) -> pl.DataFrame:  # type: ignore[type-arg]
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


def test_insider_cluster_and_ratio() -> None:
    t = _trades(
        [
            (
                date(2025, 10, 17),
                datetime(2025, 10, 20, 22, tzinfo=UTC),
                "A",
                "P",
                1000.0,
                50.0,
                False,
            ),
            (
                date(2025, 10, 24),
                datetime(2025, 10, 28, 21, tzinfo=UTC),
                "B",
                "P",
                1000.0,
                50.0,
                False,
            ),
            (
                date(2025, 11, 4),
                datetime(2025, 11, 5, 21, tzinfo=UTC),
                "C",
                "S",
                1000.0,
                50.0,
                True,
            ),
        ]
    )
    events = cluster_buy_events(t)
    assert [(d, n) for d, _, n in events] == [(date(2025, 10, 24), 2)]
    daily = pl.DataFrame(
        {
            "date": [date(2025, 10, 27), date(2025, 10, 29)],
            "close_utc": [
                datetime(2025, 10, 27, 20, tzinfo=UTC),
                datetime(2025, 10, 29, 20, tzinfo=UTC),
            ],
            "market_cap": [1e6, 1e6],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC"), "market_cap": pl.Float64},
    )
    ratio = insider_daily_ratio(t, daily).get_column("insider_net_ratio").to_list()
    # Oct 27: only the first buy was public; Oct 29: both. The planned sale never counts.
    assert ratio == [pytest.approx(0.05), pytest.approx(0.10)]


def test_fundamental_signal_scores_bounded(acme_facts) -> None:  # type: ignore[no-untyped-def]
    days = pd.bdate_range("2025-11-04", periods=30).date.tolist()
    bars = pl.DataFrame({"date": days, "close": [50.0 + i for i in range(30)]})
    close = pl.DataFrame(
        {
            "date": days,
            "close_utc": [
                datetime.combine(d, datetime.min.time(), UTC).replace(hour=21) for d in days
            ],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC")},
    )
    daily = daily_metrics(bars, snapshots(acme_facts), close, "USD", None)
    sigs = fundamental_signal_frame(daily)
    assert sigs.get_column("score").is_between(-1, 1).all()
    assert {"fundamental.revenue_growth", "fundamental.roe"} <= set(sigs.get_column("signal_type"))


def test_yahoo_parsers() -> None:
    cal = _load("yahoo_aapl_calendar.json")
    cal["Earnings Date"] = [date.fromisoformat(d) for d in cal["Earnings Date"]]
    upcoming, eps, rev = parse_calendar(cal)
    assert upcoming is not None and eps is not None and rev is not None
    hist = pd.read_json(FIXTURES / "yahoo_aapl_earnings_history.json", orient="split")
    rows = parse_earnings_history(hist)
    assert len(rows) == 4 and all(r[1] is not None for r in rows)
    assert rows[0][3] == pytest.approx(hist.iloc[0]["surprisePercent"] * 100)
    inc = pd.read_json(FIXTURES / "yahoo_atd_quarterly_income_stmt.json", orient="split")
    facts = statement_facts(inc, INCOME_ROWS, "Q", "USD")
    revenue = [f for f in facts if f.metric == "revenue"]
    assert revenue and all(f.available_at.date() > f.period_end for f in revenue)


def test_growth_falls_back_to_quarter_yoy() -> None:
    from stockscreener.fundamentals.facts import Fact

    avail = datetime(2026, 9, 1, tzinfo=UTC)
    ends = [
        date(2025, 7, 31),
        date(2025, 10, 31),
        date(2026, 1, 31),
        date(2026, 4, 30),
        date(2026, 7, 31),
    ]
    facts = [
        Fact("revenue", "Q", None, e, v, "CAD", None, None, avail)
        for e, v in zip(ends, [100.0, 105.0, 110.0, 115.0, 120.0], strict=True)
    ]
    row = add_derived(snapshots(facts)).row(-1, named=True)
    assert row["revenue_prev_ttm"] is None  # only 5 quarters: no prior-year TTM
    assert row["revenue_growth"] == pytest.approx(0.20)  # Q 2026-07 vs Q 2025-07


def test_financials_hide_misleading_ratios() -> None:
    from stockscreener.fundamentals.metrics import blank_for_financials, is_financial

    df = pl.DataFrame({"fcf_yield": [0.2], "debt_to_equity": [4.0], "pe": [12.0]})
    assert is_financial("Financial Services") and is_financial("Financials")
    assert not is_financial("Information Technology")
    out = blank_for_financials(df, "Financials").row(0, named=True)
    assert out["fcf_yield"] is None and out["debt_to_equity"] is None and out["pe"] == 12.0
