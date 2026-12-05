import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from page_autopilot import check_line, strategy_words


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
