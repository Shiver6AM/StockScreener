import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from charts import build_chart, build_score_history, build_waterfall


def _payload() -> dict:
    dates = ["2024-01-02", "2024-01-03", "2024-01-04"]
    ind = {
        k: [1.0, 2.0, None]
        for k in (
            "sma_20",
            "sma_50",
            "sma_200",
            "bb_upper",
            "bb_lower",
            "rsi_14",
            "macd",
            "macd_signal",
            "macd_hist",
        )
    }
    return {
        "dates": dates,
        "open": [10.0, 11.0, 12.0],
        "high": [11.0, 12.0, 13.0],
        "low": [9.0, 10.0, 11.0],
        "close": [10.5, 10.8, 12.5],
        "volume": [100, 200, 300],
        "currency": "CAD",
        "indicators": ind,
        "events": [
            {
                "date": "2024-01-04",
                "event": "breakout_20d",
                "direction": 1,
                "confidence": 0.8,
                "label": "Breakout",
            },
            {
                "date": "2024-01-03",
                "event": "candle.engulfing",
                "direction": -1,
                "confidence": 0.75,
                "label": "Candlestick: Engulfing",
            },
            {
                "date": "2024-01-03",
                "event": "candle.doji",
                "direction": 0,
                "confidence": 0.75,
                "label": "Candlestick: Doji",
            },
        ],
    }


def test_chart_traces_follow_toggles() -> None:
    fig = build_chart(_payload(), {"sma_50", "bollinger"}, show_events=True, show_candles=False)
    names = [t.name for t in fig.data]
    assert "SMA 50" in names and "SMA 200" not in names
    assert "Bollinger upper" in names
    assert "bullish" in names  # chart event
    assert not any(n and n.startswith("Candlestick") for n in names)

    fig2 = build_chart(_payload(), set(), show_events=False, show_candles=True)
    names2 = [t.name for t in fig2.data]
    assert "Candlestick bearish" in names2
    assert "bullish" not in names2  # doji (neutral) never drawn


def test_waterfall_starts_at_50_and_groups_small_signals() -> None:
    contribs = [{"label": f"S{i}", "points": 5.0 - i} for i in range(15)]
    fig = build_waterfall(contribs, top_n=5)
    wf = fig.data[0]
    assert wf.y[0] == "Neutral start" and wf.x[0] == 50
    assert "10 smaller signals" in list(wf.y) and list(wf.measure)[-1] == "total"


def test_score_history_has_bands_score_and_price() -> None:
    pts = [
        {"date": f"2026-01-0{i}", "composite": 50 + i, "rating": "Hold", "confidence": 60}
        for i in range(1, 6)
    ]
    th = {"strong_buy": 70, "buy": 58, "sell": 42, "strong_sell": 30}
    fig = build_score_history(pts, th, {"dates": ["2026-01-01"], "close": [10.0]})
    assert [t.name for t in fig.data] == ["Price", "Score"]
    assert len(fig.layout.shapes) == 5


def test_backtest_charts() -> None:
    from charts import (
        build_compare,
        build_equity_curve,
        build_event_study,
        build_ic_bars,
        build_rating_returns,
        build_yearly,
    )

    curve = {
        "dates": ["2024-01-02", "2024-01-03", "2024-01-04"],
        "equity": [100.0, 110.0, 99.0],
        "benchmark": [100.0, None, 102.0],
        "drawdown": [0.0, 0.0, -10.0],
        "positions": [0, 2, 2],
    }
    fig = build_equity_curve(curve, "SPY", "CAD", log=True)
    assert len(fig.data) == 3 and fig.layout.yaxis.type == "log"
    # old runs have no equal-weight series; new ones add a dotted line
    with_ew = build_equity_curve({**curve, "benchmark_ew": [100.0, 101.0, 103.0]}, "SPY", "CAD")
    assert len(with_ew.data) == 4 and with_ew.data[1].line.dash == "dot"
    years = [
        {"year": 2024, "strategy": 5.0, "benchmark": 3.0, "partial": True},
        {"year": 2025, "strategy": 1.0, "benchmark": 2.0, "partial": False},
    ]
    fig = build_yearly(years, "SPY")
    assert fig.data[0].x == ("2024*", "2025")
    assert fig.layout.xaxis.type == "category"  # part years ("2024*") must not be dropped
    rr = build_rating_returns(
        [
            {"rating": "Strong Buy", "avg_excess_return": 1.2, "observations": 10},
            {"rating": "Sell", "avg_excess_return": None, "observations": 0},
        ],
        20,
    )
    assert rr.data[0].x == ("Strong Buy",)
    ic = build_ic_bars(
        [
            {
                "label": "Technical",
                "mean_ic": 0.03,
                "t_stat": 2.1,
                "positive_share": 55,
                "days": 90,
            },
            {"label": "News", "mean_ic": None, "t_stat": None, "positive_share": None, "days": 0},
        ]
    )
    assert ic.data[0].y == ("Technical",)
    runs = [{"id": 1, "name": "A", "curve": curve}, {"id": 2, "name": "B", "curve": curve}]
    assert len(build_compare(runs).data) == 3
    types = [
        {
            "label": "Rating changed to Strong Buy",
            "count": 4,
            "horizons": [
                {"h": 1, "mean": 0.5, "mean_excess": 0.2, "n": 4, "hit_rate": 75.0},
                {"h": 5, "mean": None, "mean_excess": None, "n": 0, "hit_rate": None},
            ],
        }
    ]
    assert build_event_study(types, excess=True).data[0].y == (0.2,)


def test_optimizer_heatmap() -> None:
    from charts import build_heatmap

    hm = {
        "x": "max_hold",
        "y": "stop",
        "x_values": [20, 63],
        "y_values": [None, 10.0],
        "z": [[0.5, None], [1.2, -0.3]],
    }
    fig = build_heatmap(hm)
    tr = fig.data[0]
    assert list(tr.y) == ["none", "10"] and list(tr.x) == ["20", "63"]
    assert tr.text[0][1] == ""


def test_deep_search_charts() -> None:
    from charts import build_ic_heatmap, build_knob_ranges, build_sensitivity

    knobs = [
        {
            "label": "Momentum (group)",
            "range": 0.02,
            "values": [0.0, 1.2],
            "ic": [0.01, 0.03],
            "base": 1.2,
        },
        {"label": "Trend (group)", "range": None, "values": [0.0], "ic": [None], "base": 0.0},
    ]
    assert list(build_knob_ranges(knobs).data[0].y) == ["Momentum (group)"]
    fig = build_sensitivity(knobs[0], 0.03)
    assert list(fig.data[0].x) == ["0", "1.2"] and fig.data[0].marker.color[1] == "#e45756"
    hm = build_ic_heatmap(
        {"x": "a", "y": "b", "x_values": [0.0, 1.0], "y_values": [2.0], "ic": [[0.01, None]]}
    )
    assert hm.data[0].text[0][1] == ""


def test_paper_curve_has_account_and_benchmarks() -> None:
    from charts import build_paper_curve

    curve = [
        {"date": "2026-12-01", "equity": 10_000.0},
        {"date": "2026-12-02", "equity": 10_150.0},
    ]
    bench = {"SPY": [{"date": "2026-12-01", "value": 10_000.0}], "XIU.TO": []}
    fig = build_paper_curve(curve, bench, "CAD")
    names = [t.name for t in fig.data]
    assert names[-1] == "Account" and "SPY (buy and hold)" in names
    assert list(fig.data[-1].y) == [10_000.0, 10_150.0]
