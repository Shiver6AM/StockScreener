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
