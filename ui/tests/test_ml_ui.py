"""A3: how a machine-learning model is described."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from ml_ui import ml_lines


def test_ml_lines() -> None:
    caption, rows = ml_lines(
        {
            "trained": {
                "trees": 150,
                "rows": 1234,
                "design_years": "2008-2019",
                "features": 30,
                "horizon": 21,
            },
            "importance": {"longmom.ret_12_1": 0.2, "trend.adx": 0.05},
        }
    )
    assert "150 decision trees" in caption and "2008-2019" in caption and "21 sessions" in caption
    assert rows[0] == {"Signal": "longmom.ret_12_1", "Share of its decisions": "20.0%"}
    assert ml_lines({})[1] == []
