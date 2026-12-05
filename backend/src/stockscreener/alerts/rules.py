"""Alert rule kinds and their evaluation (pure).

The service loads recent facts about the stocks a rule watches (`AlertInputs`); `evaluate`
turns them into `Candidate` alerts. Every candidate has a `key` that names the fact it is
about (not the rule), so the same fact never alerts twice, even through two rules.

Only facts already public at `now` and no older than `LOOKBACK` are used: a new rule can
alert about the last few days (a weekend, a long weekend), never about old history.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from stockscreener.news.events import EVENT_BY_KEY, NEWS_EVENTS
from stockscreener.scoring.config import RATINGS
from stockscreener.technicals.patterns import EVENTS

LOOKBACK = timedelta(days=4)

Kind = Literal[
    "rating_change",
    "score_cross",
    "pattern",
    "insider_buying",
    "news_event",
    "pump_warning",
    "earnings_soon",
]

DEFAULT_PATTERNS = [
    "golden_cross",
    "death_cross",
    "new_52w_high",
    "new_52w_low",
    "breakout_20d",
    "breakdown_20d",
]
# News that tends to move a stock; analyst price-target notes and "M&A" chatter are left out
DEFAULT_NEWS_EVENTS = [
    "earnings_beat",
    "earnings_miss",
    "guidance_raise",
    "guidance_cut",
    "upgrade",
    "downgrade",
    "dividend_cut",
    "regulatory_approval",
    "regulatory_setback",
    "offering",
    "bankruptcy",
    "recall",
]


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RatingChangeParams(_Params):
    profile_id: int | None = None  # None = the user's default model
    # Alert only when the new rating is one of these (empty = any change)
    to_ratings: list[str] = Field(default_factory=list)

    @field_validator("to_ratings")
    @classmethod
    def _ratings(cls, v: list[str]) -> list[str]:
        bad = [r for r in v if r not in RATINGS]
        if bad:
            raise ValueError(f"unknown rating(s): {', '.join(bad)}")
        return v


class ScoreCrossParams(_Params):
    profile_id: int | None = None
    threshold: float = Field(default=70, ge=0, le=100)
    direction: Literal["above", "below"] = "above"


class PatternParams(_Params):
    events: list[str] = Field(default_factory=lambda: list(DEFAULT_PATTERNS), min_length=1)

    @field_validator("events")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        bad = [e for e in v if e not in EVENTS]
        if bad:
            raise ValueError(f"unknown chart event(s): {', '.join(bad)}")
        return v


class InsiderParams(_Params):
    min_value_usd: float = Field(default=100_000, ge=0)


class NewsParams(_Params):
    events: list[str] = Field(default_factory=lambda: list(DEFAULT_NEWS_EVENTS), min_length=1)
    min_relevance: float = Field(default=0.5, ge=0, le=1)

    @field_validator("events")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        bad = [e for e in v if e not in EVENT_BY_KEY]
        if bad:
            raise ValueError(f"unknown news event(s): {', '.join(bad)}")
        return v


class PumpParams(_Params):
    min_risk: float = Field(default=0.5, gt=0, le=1)


class EarningsParams(_Params):
    days_ahead: int = Field(default=3, ge=1, le=30)


Params = (
    RatingChangeParams
    | ScoreCrossParams
    | PatternParams
    | InsiderParams
    | NewsParams
    | PumpParams
    | EarningsParams
)


@dataclass(frozen=True)
class KindDef:
    label: str
    description: str
    params: type[_Params]


KINDS: dict[str, KindDef] = {
    "rating_change": KindDef(
        "Rating change",
        "A stock's rating changes (for example Hold to Buy) in the nightly scores.",
        RatingChangeParams,
    ),
    "score_cross": KindDef(
        "Score crosses a level",
        "A stock's score moves above (or below) a level you pick, 0-100.",
        ScoreCrossParams,
    ),
    "pattern": KindDef(
        "Chart pattern",
        "A chart event happens: golden cross, new 52-week high, breakout and so on.",
        PatternParams,
    ),
    "insider_buying": KindDef(
        "Insider buying",
        "A company insider buys shares on the open market (SEC Form 4, US stocks).",
        InsiderParams,
    ),
    "news_event": KindDef(
        "Major news",
        "A headline about the stock is tagged with an important event (earnings beat, "
        "downgrade, share offering...).",
        NewsParams,
    ),
    "pump_warning": KindDef(
        "Pump warning",
        "A burst of hype from doubtful social accounts starts (see the Social page).",
        PumpParams,
    ),
    "earnings_soon": KindDef(
        "Earnings coming up",
        "An earnings report is due within the next few days.",
        EarningsParams,
    ),
}

EMOJI = {
    "rating_change": "🔁",
    "score_cross": "📈",
    "pattern": "📊",
    "insider_buying": "🧑‍💼",
    "news_event": "📰",
    "pump_warning": "⚠️",
    "earnings_soon": "📅",
    "briefing": "☀️",
    "autopilot": "🤖",
    "test": "✅",
}


def parse_params(kind: str, raw: dict[str, object] | None) -> _Params:
    if kind not in KINDS:
        raise ValueError(f"unknown alert kind '{kind}'")
    return KINDS[kind].params.model_validate(raw or {})


# --- inputs -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ScorePoint:
    date: date
    composite: float
    rating: str
    available_at: datetime


@dataclass(frozen=True)
class ScorePair:
    """The latest stored score of a stock under one model, and the one before it."""

    security_id: int
    symbol: str
    latest: ScorePoint
    previous: ScorePoint | None


@dataclass(frozen=True)
class PatternHit:
    security_id: int
    symbol: str
    event: str  # key in technicals.patterns.EVENTS
    date: date
    available_at: datetime


@dataclass(frozen=True)
class InsiderBuy:
    security_id: int
    symbol: str
    accession: str
    insider_name: str
    role: str
    shares: float
    price: float | None
    available_at: datetime

    @property
    def value(self) -> float:
        return self.shares * (self.price or 0.0)


@dataclass(frozen=True)
class NewsHit:
    security_id: int
    symbol: str
    item_id: int
    title: str
    url: str
    event_types: tuple[str, ...]
    relevance: float
    available_at: datetime


@dataclass(frozen=True)
class PumpHit:
    security_id: int
    symbol: str
    date: date
    risk: float  # 0..1 (the signal's score is -risk)
    previous_risk: float  # the session before (0 if none)
    available_at: datetime


@dataclass(frozen=True)
class EarningsSoon:
    security_id: int
    symbol: str
    event_date: date


@dataclass
class AlertInputs:
    """Recent facts about the stocks a user watches. `scores` is keyed by model profile."""

    scores: dict[int, list[ScorePair]] = field(default_factory=dict)
    profile_names: dict[int, str] = field(default_factory=dict)
    patterns: list[PatternHit] = field(default_factory=list)
    insider_buys: list[InsiderBuy] = field(default_factory=list)
    news: list[NewsHit] = field(default_factory=list)
    pumps: list[PumpHit] = field(default_factory=list)
    earnings: list[EarningsSoon] = field(default_factory=list)


@dataclass(frozen=True)
class RuleSpec:
    """A user's rule, ready to evaluate: `profile_id` already resolved for score rules."""

    id: int
    kind: str
    params: _Params
    security_ids: frozenset[int]


@dataclass(frozen=True)
class Candidate:
    key: str
    kind: str
    rule_id: int | None
    security_id: int | None
    title: str
    body: str | None
    url: str | None
    available_at: datetime


# --- evaluation -------------------------------------------------------------------------


def _fresh(t: datetime, now: datetime) -> bool:
    return now - LOOKBACK <= t <= now


def _arrow(prev: ScorePoint, cur: ScorePoint) -> str:
    return f"{prev.rating} → {cur.rating}"


def _rating_change(
    rule: RuleSpec, p: RatingChangeParams, inp: AlertInputs, now: datetime
) -> Iterable[Candidate]:
    if p.profile_id is None:  # resolved by the service before evaluating
        return
    name = inp.profile_names.get(p.profile_id, "model")
    for s in inp.scores.get(p.profile_id, []):
        cur, prev = s.latest, s.previous
        if (
            s.security_id not in rule.security_ids
            or prev is None
            or not _fresh(cur.available_at, now)
        ):
            continue
        if cur.rating == prev.rating or (p.to_ratings and cur.rating not in p.to_ratings):
            continue
        yield Candidate(
            key=f"rating:{p.profile_id}:{s.security_id}:{cur.date.isoformat()}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=s.security_id,
            title=f"**{s.symbol}** {_arrow(prev, cur)} ({name})",
            body=f"Score {prev.composite:.0f} → {cur.composite:.0f} at the {cur.date} close.",
            url=None,
            available_at=cur.available_at,
        )


def _score_cross(
    rule: RuleSpec, p: ScoreCrossParams, inp: AlertInputs, now: datetime
) -> Iterable[Candidate]:
    if p.profile_id is None:  # resolved by the service before evaluating
        return
    name = inp.profile_names.get(p.profile_id, "model")
    t = p.threshold
    for s in inp.scores.get(p.profile_id, []):
        cur, prev = s.latest, s.previous
        if (
            s.security_id not in rule.security_ids
            or prev is None
            or not _fresh(cur.available_at, now)
        ):
            continue
        crossed = (
            prev.composite < t <= cur.composite
            if p.direction == "above"
            else prev.composite > t >= cur.composite
        )
        if not crossed:
            continue
        word = "rose above" if p.direction == "above" else "fell below"
        yield Candidate(
            key=(
                f"cross:{p.profile_id}:{s.security_id}:{cur.date.isoformat()}:{p.direction}:{t:g}"
            ),
            kind=rule.kind,
            rule_id=rule.id,
            security_id=s.security_id,
            title=f"**{s.symbol}** score {word} {t:g} ({name})",
            body=f"Score {prev.composite:.0f} → {cur.composite:.0f}, rating {cur.rating}.",
            url=None,
            available_at=cur.available_at,
        )


def _pattern(
    rule: RuleSpec, p: PatternParams, inp: AlertInputs, now: datetime
) -> Iterable[Candidate]:
    wanted = set(p.events)
    for h in inp.patterns:
        if h.security_id not in rule.security_ids or h.event not in wanted:
            continue
        if not _fresh(h.available_at, now):
            continue
        ev = EVENTS[h.event]
        yield Candidate(
            key=f"pattern:{h.security_id}:{h.event}:{h.date.isoformat()}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=h.security_id,
            title=f"**{h.symbol}** {ev.label}",
            body=f"{ev.description} ({h.date}).",
            url=None,
            available_at=h.available_at,
        )


def _money(v: float) -> str:
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:.0f}"


def _insider(
    rule: RuleSpec, p: InsiderParams, inp: AlertInputs, now: datetime
) -> Iterable[Candidate]:
    # One alert per filing (a Form 4 can list several purchases)
    by_filing: dict[tuple[int, str], list[InsiderBuy]] = {}
    for b in inp.insider_buys:
        if b.security_id in rule.security_ids and _fresh(b.available_at, now):
            by_filing.setdefault((b.security_id, b.accession), []).append(b)
    for (sec_id, accession), buys in by_filing.items():
        total = sum(b.value for b in buys)
        if total < p.min_value_usd or total <= 0:
            continue
        first = buys[0]
        role = f" ({first.role})" if first.role else ""
        yield Candidate(
            key=f"insider:{sec_id}:{accession}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=sec_id,
            title=f"**{first.symbol}** insider bought {_money(total)}",
            body=f"{first.insider_name}{role}, {sum(b.shares for b in buys):,.0f} shares.",
            url=None,
            available_at=max(b.available_at for b in buys),
        )


def _news(rule: RuleSpec, p: NewsParams, inp: AlertInputs, now: datetime) -> Iterable[Candidate]:
    wanted = set(p.events)
    by_item: dict[int, list[NewsHit]] = {}
    for h in inp.news:
        if h.security_id not in rule.security_ids or h.relevance < p.min_relevance:
            continue
        if not wanted.intersection(h.event_types) or not _fresh(h.available_at, now):
            continue
        by_item.setdefault(h.item_id, []).append(h)
    for item_id, hits in by_item.items():
        first = hits[0]
        labels = [EVENT_BY_KEY[e].label for e in first.event_types if e in wanted]
        symbols = ", ".join(f"**{h.symbol}**" for h in hits)
        yield Candidate(
            key=f"news:{item_id}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=first.security_id,
            title=f"{symbols} {' / '.join(labels)}",
            body=first.title,
            url=first.url,
            available_at=first.available_at,
        )


def _pump(rule: RuleSpec, p: PumpParams, inp: AlertInputs, now: datetime) -> Iterable[Candidate]:
    for h in inp.pumps:
        if h.security_id not in rule.security_ids or not _fresh(h.available_at, now):
            continue
        # Only when a warning starts, not every day it lasts
        if h.risk < p.min_risk or h.previous_risk >= p.min_risk:
            continue
        yield Candidate(
            key=f"pump:{h.security_id}:{h.date.isoformat()}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=h.security_id,
            title=f"**{h.symbol}** pump warning ({h.risk:.0%})",
            body="A burst of bullish posts from doubtful accounts. Be careful with hype.",
            url=None,
            available_at=h.available_at,
        )


def _earnings(
    rule: RuleSpec, p: EarningsParams, inp: AlertInputs, now: datetime, today: date
) -> Iterable[Candidate]:
    for e in inp.earnings:
        if e.security_id not in rule.security_ids:
            continue
        days = (e.event_date - today).days
        if not 0 <= days <= p.days_ahead:
            continue
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        yield Candidate(
            key=f"earnings:{e.security_id}:{e.event_date.isoformat()}",
            kind=rule.kind,
            rule_id=rule.id,
            security_id=e.security_id,
            title=f"**{e.symbol}** reports earnings {when}",
            body=f"Expected {e.event_date}.",
            url=None,
            available_at=now,
        )


def evaluate(rule: RuleSpec, inputs: AlertInputs, now: datetime, today: date) -> list[Candidate]:
    """The alerts one rule raises. `today` is the user's local date (earnings countdown)."""
    p = rule.params
    found: Iterable[Candidate]
    if isinstance(p, RatingChangeParams):
        found = _rating_change(rule, p, inputs, now)
    elif isinstance(p, ScoreCrossParams):
        found = _score_cross(rule, p, inputs, now)
    elif isinstance(p, PatternParams):
        found = _pattern(rule, p, inputs, now)
    elif isinstance(p, InsiderParams):
        found = _insider(rule, p, inputs, now)
    elif isinstance(p, NewsParams):
        found = _news(rule, p, inputs, now)
    elif isinstance(p, PumpParams):
        found = _pump(rule, p, inputs, now)
    elif isinstance(p, EarningsParams):
        found = _earnings(rule, p, inputs, now, today)
    else:  # pragma: no cover - every kind is handled above
        raise ValueError(f"unhandled params {type(p).__name__}")
    return list(found)


def evaluate_all(
    rules: Sequence[RuleSpec], inputs: AlertInputs, now: datetime, today: date
) -> list[Candidate]:
    """All rules' alerts, one per key (the first rule that raised it keeps it)."""
    seen: dict[str, Candidate] = {}
    for r in rules:
        for c in evaluate(r, inputs, now, today):
            seen.setdefault(c.key, c)
    return list(seen.values())


def news_event_options() -> list[tuple[str, str]]:
    return [(e.key, e.label) for e in NEWS_EVENTS]


def pattern_options() -> list[tuple[str, str]]:
    return [(k, e.label) for k, e in EVENTS.items()]


def describe(kind: str, params: _Params, profile_name: str | None = None) -> str:
    """A one-line plain description of a rule's settings."""
    model = f" ({profile_name})" if profile_name else ""
    if isinstance(params, RatingChangeParams):
        to = f" to {' / '.join(params.to_ratings)}" if params.to_ratings else ""
        return f"Rating changes{to}{model}"
    if isinstance(params, ScoreCrossParams):
        return f"Score moves {params.direction} {params.threshold:g}{model}"
    if isinstance(params, PatternParams):
        return ", ".join(EVENTS[e].label for e in params.events)
    if isinstance(params, InsiderParams):
        return f"Insider purchases of at least {_money(params.min_value_usd)}"
    if isinstance(params, NewsParams):
        return ", ".join(EVENT_BY_KEY[e].label for e in params.events)
    if isinstance(params, PumpParams):
        return f"Pump warning of {params.min_risk:.0%} or more starts"
    if isinstance(params, EarningsParams):
        return f"Earnings within {params.days_ahead} days"
    return KINDS[kind].label
