import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from risk_ui import risk_values


def test_risk_values_zero_means_off() -> None:
    assert risk_values(0, 50, 0, 0, 0, 0) == {
        "market_filter_days": None,
        "market_filter_sell_pct": 50.0,
        "max_position_pct": None,
        "max_per_sector": None,
        "min_hold_sessions": 0,
        "us_dividend_withholding_pct": 0.0,
    }
    v = risk_values(200, 30, 8, 3, 10, 15)
    assert v["market_filter_days"] == 200 and v["max_per_sector"] == 3
    assert v["max_position_pct"] == 8.0 and v["us_dividend_withholding_pct"] == 15.0
