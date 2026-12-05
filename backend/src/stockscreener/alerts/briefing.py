"""The daily briefing text (pure, template-based; no LLM): rating changes, biggest score
moves, upcoming earnings, notable news, insider buying and pump warnings for the stocks a
user watches. Sections are separated by blank lines so they can be split into messages."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from stockscreener.alerts.rules import (
    DEFAULT_NEWS_EVENTS,
    EarningsSoon,
    InsiderBuy,
    NewsHit,
    PumpHit,
    _money,
)
from stockscreener.news.events import EVENT_BY_KEY

TOP_MOVERS = 5
MAX_NEWS = 8
EARNINGS_DAYS = 7
NEWS_HOURS = 24
INSIDER_DAYS = 3
MIN_MOVE = 1.0  # score points; smaller moves aren't worth a line


@dataclass(frozen=True)
class Mover:
    symbol: str
    composite: float
    rating: str
    change_1d: float | None
    change_5d: float | None
    previous_rating: str | None


@dataclass
class BriefingData:
    profile_name: str
    score_date: date | None
    watched: int
    movers: list[Mover] = field(default_factory=list)
    earnings: list[EarningsSoon] = field(default_factory=list)
    news: list[NewsHit] = field(default_factory=list)
    insider_buys: list[InsiderBuy] = field(default_factory=list)
    pumps: list[PumpHit] = field(default_factory=list)


def _signed(v: float) -> str:
    return f"{v:+.0f}"


def _section(title: str, lines: Sequence[str]) -> str | None:
    return f"**{title}**\n" + "\n".join(lines) if lines else None


def build_briefing(data: BriefingData, now: datetime, today: date) -> str:
    head = f"☀️ **Daily briefing**, {today:%A %B} {today.day}"
    sub = f"{data.watched} stocks watched · scores from {data.profile_name}"
    if data.score_date:
        sub += f" ({data.score_date} close)"
    sections: list[str | None] = [f"{head}\n{sub}"]

    if data.watched == 0:
        sections.append("Your watchlists are empty. Add stocks on the Watchlists page.")
        return "\n\n".join(s for s in sections if s)

    changes = [
        f"• **{m.symbol}** {m.previous_rating} → {m.rating} (score {m.composite:.0f})"
        for m in data.movers
        if m.previous_rating and m.previous_rating != m.rating
    ]
    sections.append(_section("Rating changes", changes))

    for key, label in (("change_1d", "1 day"), ("change_5d", "5 days")):
        moved = [m for m in data.movers if abs(getattr(m, key) or 0.0) >= MIN_MOVE]
        moved.sort(key=lambda m: -abs(getattr(m, key) or 0.0))
        sections.append(
            _section(
                f"Biggest score moves ({label})",
                [
                    f"• **{m.symbol}** {_signed(getattr(m, key))} to {m.composite:.0f} ({m.rating})"
                    for m in moved[:TOP_MOVERS]
                ],
            )
        )

    soon = sorted(
        (e for e in data.earnings if 0 <= (e.event_date - today).days <= EARNINGS_DAYS),
        key=lambda e: e.event_date,
    )
    sections.append(
        _section(
            f"Earnings in the next {EARNINGS_DAYS} days",
            [f"• **{e.symbol}** {e.event_date:%a %b} {e.event_date.day}" for e in soon],
        )
    )

    since = now - timedelta(hours=NEWS_HOURS)
    wanted = set(DEFAULT_NEWS_EVENTS)
    seen: set[int] = set()
    news_lines: list[str] = []
    for n in sorted(data.news, key=lambda n: n.available_at, reverse=True):
        if n.item_id in seen or not since <= n.available_at <= now:
            continue
        events = [EVENT_BY_KEY[e].label for e in n.event_types if e in wanted]
        if not events:
            continue
        seen.add(n.item_id)
        news_lines.append(f"• **{n.symbol}** {' / '.join(events)}: {n.title[:140]}")
        if len(news_lines) >= MAX_NEWS:
            break
    sections.append(_section(f"Notable news ({NEWS_HOURS} h)", news_lines))

    buys: dict[tuple[str, str], list[InsiderBuy]] = {}
    for b in data.insider_buys:
        if now - timedelta(days=INSIDER_DAYS) <= b.available_at <= now:
            buys.setdefault((b.symbol, b.accession), []).append(b)
    sections.append(
        _section(
            f"Insider buying ({INSIDER_DAYS} days)",
            [
                f"• **{sym}** {_money(sum(b.value for b in bs))} by {bs[0].insider_name}"
                for (sym, _), bs in buys.items()
                if sum(b.value for b in bs) > 0
            ],
        )
    )

    sections.append(
        _section(
            "Pump warnings",
            [f"• **{p.symbol}** ({p.risk:.0%}): hype from doubtful accounts" for p in data.pumps],
        )
    )

    if all(s is None for s in sections[1:]):
        sections.append("A quiet day: no rating changes, big moves, earnings or major news.")
    return "\n\n".join(s for s in sections if s)
