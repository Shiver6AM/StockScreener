"""Every signal the model can weight, grouped into category -> group.

Built from the signal registries, so new signals appear in the model editor automatically
(with weight 1 inside their group until the user changes it).
"""

from dataclasses import dataclass
from functools import cache
from typing import Literal

from stockscreener.fundamentals.signals import EVENT_LABELS, FUNDAMENTAL_SIGNALS, INSIDER_SIGNAL
from stockscreener.news.events import NEWS_EVENTS
from stockscreener.news.signals import NEWS_EVENT_PREFIX, NEWS_SIGNALS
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


@dataclass(frozen=True)
class SignalEntry:
    signal_type: str
    label: str
    category: str
    group: str
    kind: Kind


CATEGORIES: dict[str, str] = {
    "technical": "Technical",
    "fundamental": "Fundamental",
    "news": "News sentiment",
}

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
    GroupDef("chart_events", "technical", "Chart events", "Crosses, breakouts, gaps", "event"),
    GroupDef("candles", "technical", "Candlestick patterns", "One- to three-day patterns", "event"),
    GroupDef("growth", "fundamental", "Growth", "Revenue and earnings growth", "continuous"),
    GroupDef(
        "quality", "fundamental", "Profitability", "Margins and return on equity", "continuous"
    ),
    GroupDef("balance_sheet", "fundamental", "Balance sheet", "Debt levels", "continuous"),
    GroupDef(
        "valuation", "fundamental", "Valuation", "Cheap or expensive vs history", "continuous"
    ),
    GroupDef("insiders", "fundamental", "Insiders", "Insider buying and selling", "continuous"),
    GroupDef("earnings", "fundamental", "Earnings surprises", "Beats and misses", "event"),
    GroupDef("sentiment", "news", "News sentiment", "Tone of recent articles", "continuous"),
    GroupDef("attention", "news", "News attention", "More coverage than usual", "continuous"),
    GroupDef("news_events", "news", "News events", "Upgrades, guidance, deals …", "event"),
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
    for f in FUNDAMENTAL_SIGNALS:
        out.append(SignalEntry(f.key, f.label, "fundamental", _FUND_GROUP[f.key], "continuous"))
    out.append(
        SignalEntry(
            INSIDER_SIGNAL.key, INSIDER_SIGNAL.label, "fundamental", "insiders", "continuous"
        )
    )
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
    return tuple(out)


@cache
def catalog_by_type() -> dict[str, SignalEntry]:
    return {e.signal_type: e for e in signal_catalog()}


def signals_in_group(group: str) -> list[SignalEntry]:
    return [e for e in signal_catalog() if e.group == group]


EVENT_PREFIXES = ("event.", "candle.")


def is_event_type(signal_type: str) -> bool:
    return signal_type.startswith(EVENT_PREFIXES)
