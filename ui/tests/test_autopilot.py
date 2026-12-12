import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from page_autopilot import check_line, gate_lines, progress_lines, strategy_words


def test_check_line() -> None:
    assert check_line({"check": "Beats the index", "passed": True, "value": 2.345}) == (
        "✅ Beats the index (2.35)"
    )
    assert check_line({"check": "PBO below 0.2", "passed": False, "value": None}) == (
        "❌ PBO below 0.2"
    )
    assert check_line({"check": "Trial", "passed": None, "value": True}).startswith("❔ Trial")


def test_strategy_words() -> None:
    s = {
        "max_positions": 8,
        "rebalance_every": 5,
        "stop_loss_pct": 12.0,
        "max_hold_sessions": 60,
        "entry_ratings": ["Buy", "Strong Buy"],
    }
    words = strategy_words(s)
    assert words.startswith("up to 8 stocks; new buys every 5 days; stop-loss 12%")
    assert "buys on Buy / Strong Buy" in words
    assert strategy_words(None) == "—"


def test_strategy_words_risk_rules() -> None:
    words = strategy_words(
        {
            "max_positions": 10,
            "market_filter_days": 200,
            "max_per_sector": 3,
            "us_dividend_withholding_pct": 15,
        }
    )
    assert "below its 200-day average" in words and "at most 3 per sector" in words
    assert "15% US dividend tax counted" in words


def test_gate_lines_group_the_goal_and_its_alternative() -> None:
    old = [{"check": "a", "passed": True, "value": 1}]
    assert gate_lines(old) == ["✅ a (1)"]
    gates = [
        {"check": "Beats the index", "passed": False, "value": -0.5, "group": "goal"},
        {"check": "PBO", "passed": True, "value": 0.1, "group": "required"},
        {"check": "Beats the champion", "passed": True, "value": 6.4, "group": "champion"},
    ]
    lines = gate_lines(gates)
    assert lines[0] == "**Always required**" and lines[1].startswith("✅ PBO")
    assert lines.index("**Goal: beat the index**") < lines.index(
        "**Or: a clear step up from the champion**"
    )


def test_progress_lines() -> None:
    p = {
        "findings": [
            {"status": "ok", "title": "Experiments are running", "detail": "9 this week."},
            {"status": "problem", "title": "Nothing gets through", "detail": "0 of 30."},
        ]
    }
    lines = progress_lines(p)
    assert lines[0] == "✅ **Experiments are running**: 9 this week."
    assert lines[1].startswith("⚠️ **Nothing gets through**")
    assert progress_lines({}) == []
