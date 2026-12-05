"""Every indicator, event, signal and metric the app shows must have a glossary entry in
ui/streamlit/guide_content.md (so new ones can't ship undocumented)."""

import re
from pathlib import Path

import pytest

from stockscreener.api.routers.fundamentals import SNAPSHOT_METRICS, VALUATION_METRICS
from stockscreener.fundamentals.signals import (
    EVENT_LABELS,
    FUNDAMENTAL_SIGNALS,
    INSIDER_SIGNALS,
    SECTOR_VALUE_SIGNAL,
)
from stockscreener.news.events import NEWS_EVENTS
from stockscreener.news.signals import NEWS_SIGNALS
from stockscreener.social.signals import SOCIAL_SIGNALS
from stockscreener.technicals.indicators import INDICATORS
from stockscreener.technicals.patterns import CANDLESTICKS, EVENTS
from stockscreener.technicals.signals import CONTINUOUS

GUIDE = Path(__file__).resolve().parents[3] / "ui" / "streamlit" / "guide_content.md"


def _covered() -> set[str]:
    text = GUIDE.read_text(encoding="utf-8")
    covered: set[str] = set()
    for header in re.findall(r"<!--\s*term:(.+?)-->", text):
        m = re.search(r"covers:([^|]+)", header)
        if m:
            covered |= {c.strip() for c in m.group(1).split(",") if c.strip()}
    return covered


@pytest.mark.skipif(not GUIDE.exists(), reason="UI folder not present")
def test_glossary_covers_everything_shown() -> None:
    required = (
        {f"ind:{k}" for k in INDICATORS}
        | {f"event:{k}" for k in EVENTS}
        | {f"candle:{k}" for k, _ in CANDLESTICKS.values()}
        | {f"signal:{s.key}" for s in CONTINUOUS}
        | {f"signal:{s.key}" for s in FUNDAMENTAL_SIGNALS}
        | {f"signal:{s.key}" for s in INSIDER_SIGNALS}
        | {f"signal:{SECTOR_VALUE_SIGNAL.key}"}
        | {f"event:{k.removeprefix('event.')}" for k in EVENT_LABELS}
        | {f"metric:{k}" for k, _, _ in SNAPSHOT_METRICS + VALUATION_METRICS}
        | {f"signal:{k}" for k in NEWS_SIGNALS}
        | {f"event:news_{e.key}" for e in NEWS_EVENTS}
        | {f"signal:{k}" for k in SOCIAL_SIGNALS}
    )
    missing = sorted(required - _covered())
    assert not missing, f"Add glossary entries (covers:) for: {missing}"
