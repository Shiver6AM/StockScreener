"""Every signal the model can weight, grouped into category -> group.

Built from the signal registries, so new signals appear in the model editor automatically
(with weight 1 inside their group until the user changes it). Signals and groups added after
a model was saved start switched off in it (`added_in` vs `ModelConfig.schema_version`), so
a saved model scores the same as before.
"""

from dataclasses import dataclass, replace
from functools import cache
from typing import Literal

from stockscreener.fundamentals.signals import (
    EVENT_LABELS,
    FUNDAMENTAL_SIGNALS,
    INSIDER_SIGNALS,
    SECTOR_VALUE_SIGNAL,
)
from stockscreener.news.events import NEWS_EVENTS
from stockscreener.news.signals import NEWS_EVENT_PREFIX, NEWS_SIGNALS
from stockscreener.social.signals import SOCIAL_SIGNALS
from stockscreener.technicals.patterns import CANDLESTICKS, EVENTS
from stockscreener.technicals.signals import CONTINUOUS

Kind = Literal["continuous", "event"]


@dataclass(frozen=True)
class GroupDef:
    key: str
    category: str
    label: str
    description: str
    kind: Kind  # continuous: latest reading; event: decaying one-off events
    added_in: int = 1  # model schema version that introduced it


@dataclass(frozen=True)
class SignalEntry:
    signal_type: str
    label: str
    category: str
    group: str
    kind: Kind
    added_in: int = 1


CATEGORIES: dict[str, str] = {
    "technical": "Technical",
    "fundamental": "Fundamental",
    "news": "News sentiment",
    "social": "Social sentiment",
}
# Collected only from when the app started (no history): left out of backtest-based tuning
NO_HISTORY_CATEGORIES = ("news", "social")

GROUPS: list[GroupDef] = [
    GroupDef(
        "trend", "technical", "Trend", "Direction and strength of the price trend", "continuous"
    ),
    GroupDef(
        "momentum", "technical", "Momentum", "How hard the price has been pushing", "continuous"
    ),
    GroupDef(
        "volatility",
        "technical",
        "Bollinger position",
        "Where price sits in its bands",
        "continuous",
    ),
    GroupDef("volume", "technical", "Volume", "Whether volume backs the moves", "continuous"),
    GroupDef("relative", "technical", "Relative strength", "Return vs the market", "continuous"),
    GroupDef("range", "technical", "52-week range", "Position in the yearly range", "continuous"),
    GroupDef(
        "longmom",
        "technical",
        "12-month momentum",
        "Last year's winners tend to keep winning (skips the last month)",
        "continuous",
        added_in=2,
    ),
    GroupDef(
        "reversal",
        "technical",
        "Short-term reversal",
        "Last month's losers tend to bounce, winners to give back",
        "continuous",
        added_in=2,
    ),
    GroupDef("chart_events", "technical", "Chart events", "Crosses, breakouts, gaps", "event"),
    GroupDef("candles", "technical", "Candlestick patterns", "One- to three-day patterns", "event"),
    GroupDef("growth", "fundamental", "Growth", "Revenue and earnings growth", "continuous"),
    GroupDef(
        "quality",
        "fundamental",
        "Profitability",
        "Margins, return on equity and gross profit on assets",
        "continuous",
    ),
    GroupDef("balance_sheet", "fundamental", "Balance sheet", "Debt levels", "continuous"),
    GroupDef(
        "valuation",
        "fundamental",
        "Valuation",
        "Cheap or expensive vs its own history and its sector",
        "continuous",
    ),
    GroupDef("insiders", "fundamental", "Insiders", "Insider buying and selling", "continuous"),
    GroupDef("earnings", "fundamental", "Earnings surprises", "Beats and misses", "event"),
    GroupDef("sentiment", "news", "News sentiment", "Tone of recent articles", "continuous"),
    GroupDef("attention", "news", "News attention", "More coverage than usual", "continuous"),
    GroupDef("news_events", "news", "News events", "Upgrades, guidance, deals …", "event"),
    # Phase 6: Reddit (off in models saved before it)
    GroupDef(
        "social_sentiment",
        "social",
        "Social sentiment",
        "Tone of recent Reddit posts, weighted by each account's track record",
        "continuous",
        added_in=3,
    ),
    GroupDef(
        "social_attention",
        "social",
        "Social chatter",
        "More posts than usual, in the direction of their tone",
        "continuous",
        added_in=3,
    ),
    GroupDef(
        "social_warnings",
        "social",
        "Pump warnings",
        "Hype bursts from new, spammy or poor-record accounts (only ever negative)",
        "continuous",
        added_in=3,
    ),
]
GROUP_BY_KEY = {g.key: g for g in GROUPS}

_FUND_GROUP = {
    "fundamental.revenue_growth": "growth",
    "fundamental.earnings_growth": "growth",
    "fundamental.net_margin": "quality",
    "fundamental.roe": "quality",
    "fundamental.debt_to_equity": "balance_sheet",
    "fundamental.fcf_yield": "valuation",
    "fundamental.pe_vs_history": "valuation",
    "fundamental.ps_vs_history": "valuation",
    "fundamental.gross_profitability": "quality",
    "fundamental.value_vs_sector": "valuation",
}
# R3 signals (docs/MODEL_OPTIMIZATION.md §2): off in models saved before them
ADDED_IN: dict[str, int] = {
    "longmom.ret_12_1": 2,
    "reversal.ret_21": 2,
    "fundamental.gross_profitability": 2,
    "fundamental.value_vs_sector": 2,
    "insider.opportunistic_90d": 2,
    **{k: 3 for k in SOCIAL_SIGNALS},  # Phase 6
}
_SOCIAL_GROUP = {
    "social.sentiment_3d": "social_sentiment",
    "social.sentiment_7d": "social_sentiment",
    "social.buzz": "social_attention",
    "social.pump_risk": "social_warnings",
}


@cache
def signal_catalog() -> tuple[SignalEntry, ...]:
    out: list[SignalEntry] = []
    for s in CONTINUOUS:
        out.append(SignalEntry(s.key, s.label, "technical", s.group, "continuous"))
    for key, ev in EVENTS.items():
        out.append(SignalEntry(f"event.{key}", ev.label, "technical", "chart_events", "event"))
    for key, label in CANDLESTICKS.values():
        if key == "doji":  # neutral by design: never moves a score
            continue
        out.append(SignalEntry(f"candle.{key}", label, "technical", "candles", "event"))
    for f in [*FUNDAMENTAL_SIGNALS, SECTOR_VALUE_SIGNAL]:
        out.append(SignalEntry(f.key, f.label, "fundamental", _FUND_GROUP[f.key], "continuous"))
    for ins in INSIDER_SIGNALS:
        out.append(SignalEntry(ins.key, ins.label, "fundamental", "insiders", "continuous"))
    out.append(
        SignalEntry(
            "event.insider_cluster_buy",
            EVENT_LABELS["event.insider_cluster_buy"],
            "fundamental",
            "insiders",
            "event",
        )
    )
    out.append(
        SignalEntry(
            "event.earnings_surprise",
            EVENT_LABELS["event.earnings_surprise"],
            "fundamental",
            "earnings",
            "event",
        )
    )
    for key in ("news.sentiment_3d", "news.sentiment_14d"):
        out.append(SignalEntry(key, NEWS_SIGNALS[key], "news", "sentiment", "continuous"))
    out.append(
        SignalEntry("news.buzz", NEWS_SIGNALS["news.buzz"], "news", "attention", "continuous")
    )
    for nev in NEWS_EVENTS:
        if nev.direction != 0:
            out.append(
                SignalEntry(
                    f"{NEWS_EVENT_PREFIX}{nev.key}",
                    f"News: {nev.label}",
                    "news",
                    "news_events",
                    "event",
                )
            )
    for key, label in SOCIAL_SIGNALS.items():
        out.append(SignalEntry(key, label, "social", _SOCIAL_GROUP[key], "continuous"))
    return tuple(replace(e, added_in=ADDED_IN.get(e.signal_type, 1)) for e in out)


@cache
def catalog_by_type() -> dict[str, SignalEntry]:
    return {e.signal_type: e for e in signal_catalog()}


def signals_in_group(group: str) -> list[SignalEntry]:
    return [e for e in signal_catalog() if e.group == group]


def newer_than(version: int) -> tuple[list[GroupDef], list[SignalEntry]]:
    """Groups and signals a model saved at this schema version doesn't know about."""
    return (
        [g for g in GROUPS if g.added_in > version],
        [e for e in signal_catalog() if e.added_in > version],
    )


EVENT_PREFIXES = ("event.", "candle.")


def is_event_type(signal_type: str) -> bool:
    return signal_type.startswith(EVENT_PREFIXES)
