import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

import guide

STREAMLIT_DIR = Path(__file__).resolve().parents[1] / "streamlit"


def test_content_parses_with_required_sections() -> None:
    e = guide.entries()
    for key in (
        "chart.price",
        "chart.volume",
        "chart.rsi",
        "chart.macd",
        "signals.readings",
        "signals.events",
        "signals.hit_rates",
        "fundamentals",
        "insiders",
        "earnings",
    ):
        entry = e[f"section:{key}"]
        assert entry.title and "### What you're looking at" in entry.body
        assert "### Watch out for" in entry.body or key == "signals.events"
    assert len(guide.terms()) >= 30
    assert all(t.covers for t in guide.terms())


def test_every_guide_button_has_content() -> None:
    used = set()
    for f in STREAMLIT_DIR.glob("*.py"):
        used |= set(re.findall(r'guide_button\(\s*"([^"]+)"', f.read_text()))
        used |= set(re.findall(r'\("((?:chart|signals)\.[a-z_]+)", "ⓘ', f.read_text()))
    assert used, "no guide buttons found"
    missing = {k for k in used if f"section:{k}" not in guide.entries()}
    assert not missing


def test_insights_use_current_values() -> None:
    chart = {
        "dates": ["2026-01-01", "2026-01-02", "2026-01-05"],
        "close": [100.0, 101.0, 110.0],
        "indicators": {
            "sma_50": [None, 100.0, 100.0],
            "sma_200": [None, 90.0, 95.0],
            "bb_pctb": [0.5, 0.6, 0.9],
            "rsi_14": [50.0, 60.0, 75.0],
            "rel_volume_20": [1.0, 1.0, 3.0],
            "macd": [0.1, 0.2, 0.5],
            "macd_signal": [0.1, 0.1, 0.2],
            "macd_hist": [0.0, 0.1, 0.3],
        },
    }
    price = " ".join(guide.chart_insights("chart.price", chart))
    assert "10.0% above** the 50-day" in price and "upper" in price
    assert "75" in guide.chart_insights("chart.rsi", chart)[0]
    assert "spike" in guide.chart_insights("chart.volume", chart)[0]
    assert "growing" in " ".join(guide.chart_insights("chart.macd", chart))
    assert guide.chart_insights("chart.rsi", {"dates": []}) == []


def test_every_visual_reference_exists_and_sections_are_illustrated() -> None:
    import guide_visuals

    used: set[str] = set()
    for e in guide.entries().values():
        used |= set(guide.visual_keys(e.body))
    missing = used - set(guide_visuals.VISUALS)
    assert not missing, f"unknown visuals: {missing}"
    for key in (
        "chart.price",
        "chart.volume",
        "chart.rsi",
        "chart.macd",
        "fundamentals",
        "insiders",
        "earnings",
        "news",
    ):
        assert guide.visual_keys(guide.section(key).body), f"{key} has no example chart"
    for k in guide_visuals.VISUALS:
        fig = guide_visuals.visual(k)
        assert fig is not None and (fig.data or fig.layout.shapes)


def test_scoring_sections_and_insights() -> None:
    e = guide.entries()
    for key in ("score.overview", "score.breakdown", "score.history", "models.editor", "screener"):
        body = e[f"section:{key}"].body
        assert "### What you're looking at" in body and "### Watch out for" in body
    res = {
        "composite": 66.0,
        "rating": "Buy",
        "confidence": 70,
        "profile": {"name": "Swing"},
        "categories": [
            {"key": "technical", "label": "Technical", "score": 0.5, "points": 12.0},
            {"key": "news", "label": "News sentiment", "score": None, "points": 0.0},
        ],
        "contributions": [{"label": "RSI (14)", "points": 4.0}],
    }
    notes = " ".join(guide.score_insights(res))
    assert "66" in notes and "technical" in notes and "news sentiment" in notes


def test_backtest_sections_and_terms() -> None:
    e = guide.entries()
    for key in (
        "backtest.setup",
        "backtest.results",
        "backtest.walk_forward",
        "backtest.attribution",
        "backtest.compare",
        "backtest.events",
        "backtest.time_machine",
    ):
        assert f"section:{key}" in e
    covered = {c for t in guide.terms() for c in t.covers}
    for c in ("backtest:sharpe", "backtest:max_drawdown", "backtest:survivorship", "backtest:ic"):
        assert c in covered
