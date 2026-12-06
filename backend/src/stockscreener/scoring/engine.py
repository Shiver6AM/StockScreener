"""score(): one pure function for live scores, score history and backtests.

Composite (0-100) = 50 + 50 x the weighted average of category scores (-1..+1). Each
category is a weighted average of its groups, each continuous group a weighted average of
its latest readings. Event groups add up recent events, each fading with the group's
half-life, and are capped at +/-1. Every signal's contribution is reported in points, and
the contributions add up exactly to composite - 50.

Missing data is left out (the weights of what is present are rescaled) and lowers the
confidence instead of pulling the score towards 50.
"""

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from stockscreener.news.signals import NewsObs, daily_news_signals
from stockscreener.scoring.catalog import (
    CATEGORIES,
    GROUP_BY_KEY,
    GROUPS,
    SignalEntry,
    catalog_by_type,
    signals_in_group,
)
from stockscreener.scoring.config import DEFAULT_HALF_LIFE, ModelConfig, all_on
from stockscreener.scoring.pit import TORONTO, NewsRecord, PointInTimeView, SecurityRef

NEWS_LOOKBACK_DAYS = 33  # 30 days of "normal" coverage + the 3-day window, for news.buzz
_CATEGORY_PREFIXES = {
    "technical": ("trend.", "momentum.", "volatility.", "volume.", "relative.", "range."),
    "fundamental": ("fundamental.", "insider."),
    "social": ("social.",),
}


@dataclass
class Contribution:
    signal_type: str
    label: str
    category: str
    group: str
    signal_score: float  # the signal's own -1..+1 reading (after decay, for events)
    points: float  # effect on the composite, in points (sum of all = composite - 50)
    evidence: list[dict[str, object]] = field(default_factory=list)


@dataclass
class CategoryResult:
    key: str
    label: str
    score: float | None  # -1..+1, None if no data
    points: float
    weight_share: float  # share of the composite this category carried (0..1)
    coverage: float  # share of its configured weight that had data (0..1)


@dataclass
class ScoreResult:
    security_id: int
    as_of: datetime
    composite: float
    rating: str
    raw_rating: str  # before rules
    confidence: int
    coverage: float
    agreement: float
    categories: list[CategoryResult]
    contributions: list[Contribution]
    flags: list[str]
    data_date: date | None

    def to_dict(self) -> dict[str, object]:
        d = asdict(self)
        d["as_of"] = self.as_of.isoformat()
        d["data_date"] = self.data_date.isoformat() if self.data_date else None
        return d


def _decay(age_days: float, half_life: float) -> float:
    return float(0.5 ** (max(age_days, 0.0) / half_life))


def _age_days(view: PointInTimeView, when: datetime) -> float:
    return (view.as_of - when).total_seconds() / 86400


def _news_signals(
    view: PointInTimeView, config: ModelConfig
) -> tuple[dict[str, float], list[NewsRecord]]:
    """news.sentiment_3d / 14d / buzz computed from the articles themselves, so the model's
    own source and author weights (and the sentiment half-life) apply."""
    items = view.news(view.as_of - timedelta(days=NEWS_LOOKBACK_DAYS))
    hl = config.group("news", "sentiment").half_life_days or DEFAULT_HALF_LIFE["sentiment"] or 3.0
    src_over = config.news.source_weights
    auth_over = config.news.author_weights
    obs: list[NewsObs] = []
    used: list[NewsRecord] = []
    for n in items:
        sw = src_over.get(str(n.source_id), n.source_weight)
        if n.author_id is not None and str(n.author_id) in auth_over:
            aw = auth_over[str(n.author_id)]
        else:
            aw = 0.0 if n.author_muted else n.author_weight
        w = n.relevance * sw * aw * _decay(_age_days(view, n.available_at), hl)
        if w <= 0:
            continue
        obs.append(NewsObs(n.available_at, n.sentiment, n.confidence, w, n.events, n.relevance))
        used.append(n)
    rows = daily_news_signals(obs, [(view.as_of.date(), view.as_of)])
    return {str(r["signal_type"]): float(r["score"]) for r in rows}, used  # type: ignore[arg-type]


def _news_evidence(
    items: list[NewsRecord], view: PointInTimeView, days: int
) -> list[dict[str, object]]:
    recent = [n for n in items if n.available_at > view.as_of - timedelta(days=days)]
    recent.sort(key=lambda n: abs(n.sentiment) * n.relevance, reverse=True)
    return [
        {
            "item_id": n.item_id,
            "title": n.title,
            "url": n.url,
            "source": n.source_name,
            "author": n.author_name,
            "sentiment": round(n.sentiment, 3),
            "available_at": n.available_at.isoformat(),
        }
        for n in recent[:5]
    ]


@dataclass
class _GroupOut:
    score: float | None
    coverage: float
    parts: list[tuple[SignalEntry, float, float, list[dict[str, object]]]]  # entry, value, share


def _continuous_group(
    entries: list[SignalEntry],
    config: ModelConfig,
    view: PointInTimeView,
    news_values: dict[str, float],
    news_items: list[NewsRecord],
    category: str,
    group: str,
) -> _GroupOut:
    gc = config.group(category, group)
    max_age = timedelta(days=config.freshness.for_category(category))
    present: list[tuple[SignalEntry, float, float, list[dict[str, object]]]] = []
    total_w = 0.0
    for e in entries:
        w = gc.signal_weight(e.signal_type)
        if w <= 0:
            continue
        total_w += w
        evidence: list[dict[str, object]] = []
        if category == "news":
            if e.signal_type not in news_values:
                continue
            value = news_values[e.signal_type]
            evidence = _news_evidence(
                news_items, view, 3 if e.signal_type.endswith(("3d", "buzz")) else 14
            )
        else:
            obs = view.latest_signal(e.signal_type, max_age)
            if obs is None:
                continue
            value = obs.score
            evidence = [{"date": obs.date.isoformat(), "value": obs.value}]
        present.append((e, max(-1.0, min(1.0, value)), w, evidence))
    if not present or total_w == 0:
        return _GroupOut(None, 0.0, [])
    pw = sum(w for _, _, w, _ in present)
    parts = [(e, v, w / pw, ev) for e, v, w, ev in present]
    score = sum(v * share for _, v, share, _ in parts)
    return _GroupOut(score, pw / total_w, parts)


def _event_group(
    entries: list[SignalEntry],
    config: ModelConfig,
    view: PointInTimeView,
    category: str,
    group: str,
    base_present: bool,
) -> _GroupOut:
    """Recent events, each fading with the half-life, summed and capped at +/-1. A group with
    no recent events scores 0 (nothing happened) as long as the category has data at all."""
    if not base_present:
        return _GroupOut(None, 0.0, [])
    gc = config.group(category, group)
    hl = gc.half_life_days or DEFAULT_HALF_LIFE.get(group) or 5.0
    weights = {e.signal_type: gc.signal_weight(e.signal_type) for e in entries}
    active = {k: w for k, w in weights.items() if w > 0}
    if not active:
        return _GroupOut(None, 0.0, [])
    mean_w = sum(active.values()) / len(active)
    since = view.as_of - timedelta(days=hl * 4)
    by_type: dict[str, list[tuple[float, dict[str, object]]]] = {}
    for ev in view.events(active.keys(), since):
        d = _decay(_age_days(view, ev.available_at), hl)
        label = (ev.details or {}).get("label") if isinstance(ev.details, dict) else None
        by_type.setdefault(ev.signal_type, []).append(
            (
                ev.score * d,
                {
                    "date": ev.date.isoformat(),
                    "score": round(ev.score, 3),
                    "faded_to": round(ev.score * d, 3),
                    **({"label": label} if label else {}),
                },
            )
        )
    raw: list[tuple[SignalEntry, float, float, list[dict[str, object]]]] = []
    for e in entries:
        if e.signal_type not in by_type or e.signal_type not in active:
            continue
        evs = by_type[e.signal_type]
        value = max(-1.0, min(1.0, sum(v for v, _ in evs)))
        raw.append((e, value, active[e.signal_type] / mean_w, [x for _, x in evs][-5:]))
    total = sum(v * s for _, v, s, _ in raw)
    scale = 1.0 if abs(total) <= 1 else 1.0 / abs(total)
    # share-weighted parts whose (value x share) sum to the capped group score
    parts = [(e, v, s * scale, ev) for e, v, s, ev in raw]
    return _GroupOut(max(-1.0, min(1.0, total)), 1.0, parts)


def score(
    security: SecurityRef, as_of: datetime, view: PointInTimeView, config: ModelConfig
) -> ScoreResult:
    if view.as_of != as_of or view.security.id != security.id:
        raise ValueError("view does not match security/as_of")
    if config.ml is not None:
        return _score_ml(security, as_of, view, config)

    news_values, news_items = _news_signals(view, config)
    base: dict[str, bool] = {
        cat: view.has_any_signal(prefixes, timedelta(days=config.freshness.for_category(cat)))
        for cat, prefixes in _CATEGORY_PREFIXES.items()
    }
    base["news"] = "news.sentiment_14d" in news_values

    cat_results: list[CategoryResult] = []
    # (category, group, group weight share within category, _GroupOut)
    cat_scores: dict[str, tuple[float, list[tuple[str, float, _GroupOut]], float]] = {}
    for cat in CATEGORIES:
        if config.category_weight(cat) <= 0:
            continue
        groups: list[tuple[str, float, _GroupOut]] = []
        total_gw = 0.0
        coverage_num = 0.0
        for gdef in GROUPS:
            if gdef.category != cat:
                continue
            gc = config.group(cat, gdef.key)
            if gc.weight <= 0:
                continue
            total_gw += gc.weight
            entries = signals_in_group(gdef.key)
            if gdef.kind == "event":
                out = _event_group(entries, config, view, cat, gdef.key, base[cat])
            else:
                out = _continuous_group(
                    entries, config, view, news_values, news_items, cat, gdef.key
                )
            coverage_num += gc.weight * out.coverage
            if out.score is not None:
                groups.append((gdef.key, gc.weight, out))
        if total_gw == 0:
            continue
        pw = sum(w for _, w, _ in groups)
        cov = coverage_num / total_gw
        if pw == 0:
            cat_scores[cat] = (float("nan"), [], cov)
            continue
        shares = [(g, w / pw, out) for g, w, out in groups]
        cat_scores[cat] = (sum(s * (out.score or 0.0) for _, s, out in shares), shares, cov)

    total_cw = sum(config.category_weight(c) for c in cat_scores)
    present_cats = {c: v for c, v in cat_scores.items() if not math.isnan(v[0])}
    present_cw = sum(config.category_weight(c) for c in present_cats)

    contributions: list[Contribution] = []
    composite_raw = 0.0
    for cat, (cscore, shares, cov) in cat_scores.items():
        cw = config.category_weight(cat)
        present = cat in present_cats and present_cw > 0
        cshare = cw / present_cw if present else 0.0
        if present:
            composite_raw += cshare * cscore
            for group, gshare, out in shares:
                for e, value, sshare, ev in out.parts:
                    pts = 50 * cshare * gshare * sshare * value
                    contributions.append(
                        Contribution(
                            e.signal_type,
                            e.label,
                            cat,
                            group,
                            round(value, 4),
                            round(pts, 3),
                            ev,
                        )
                    )
        cat_results.append(
            CategoryResult(
                cat,
                CATEGORIES[cat],
                round(cscore, 4) if present else None,
                round(50 * cshare * cscore, 2) if present else 0.0,
                round(cshare, 4),
                round(cov, 4),
            )
        )

    composite = round(max(0.0, min(100.0, 50 + 50 * composite_raw)), 1)
    coverage = (
        sum(config.category_weight(c) * cat_scores[c][2] for c in cat_scores) / total_cw
        if total_cw
        else 0.0
    )
    group_pts = [
        50 * (config.category_weight(c) / present_cw) * gshare * (out.score or 0.0)
        for c, (_, shares, _) in present_cats.items()
        for _, gshare, out in shares
    ]
    abs_sum = sum(abs(p) for p in group_pts)
    agreement = abs(sum(group_pts)) / abs_sum if abs_sum > 0 else 0.0
    confidence = round(100 * coverage * (0.5 + 0.5 * agreement))

    raw_rating = config.thresholds.rating(composite)
    rating, flags = _apply_rules(security, view, config, raw_rating, confidence, present_cw == 0)
    contributions.sort(key=lambda c: abs(c.points), reverse=True)
    return ScoreResult(
        security_id=security.id,
        as_of=as_of,
        composite=composite,
        rating=rating,
        raw_rating=raw_rating,
        confidence=confidence,
        coverage=round(coverage, 4),
        agreement=round(agreement, 4),
        categories=cat_results,
        contributions=contributions,
        flags=flags,
        data_date=view.last_bar_date(),
    )


def readings(
    security: SecurityRef, as_of: datetime, view: PointInTimeView, config: ModelConfig
) -> tuple[dict[str, float], ScoreResult]:
    """Every signal's reading as the model with every signal at weight 1 uses it (what a
    machine-learning model reads, in training and in scoring)."""
    full = score(security, as_of, view, all_on(config))
    return {c.signal_type: c.signal_score for c in full.contributions}, full


def _score_ml(
    security: SecurityRef, as_of: datetime, view: PointInTimeView, config: ModelConfig
) -> ScoreResult:
    m = config.ml
    if m is None:
        raise ValueError("not a machine-learning model")
    values, full = readings(security, as_of, view, config)
    evidence = {c.signal_type: c.evidence for c in full.contributions}
    x = m.vector(values)
    prediction, parts = m.attribute(x)
    composite = m.composite(prediction)
    raw = [50 * p / m.scale for p in parts]
    total = sum(raw)
    factor = (composite - 50) / total if abs(total) > 1e-9 else 0.0
    catalog = catalog_by_type()
    imp = m.importance or {f: 1.0 / len(m.features) for f in m.features}
    contributions: list[Contribution] = []
    cat_pts: dict[str, float] = {}
    cat_imp: dict[str, float] = {}
    cat_have: dict[str, float] = {}
    group_pts: dict[str, float] = {}
    present_imp = 0.0
    for f, v, pts in zip(m.features, x, raw, strict=True):
        entry = catalog.get(f)
        cat = entry.category if entry else "technical"
        group = entry.group if entry else ""
        here = not math.isnan(v)
        w = imp.get(f, 0.0)
        cat_imp[cat] = cat_imp.get(cat, 0.0) + w
        if here:
            present_imp += w
            cat_have[cat] = cat_have.get(cat, 0.0) + w
        p = pts * factor
        cat_pts[cat] = cat_pts.get(cat, 0.0) + p
        group_pts[group] = group_pts.get(group, 0.0) + p
        if here or abs(p) >= 0.0005:
            contributions.append(
                Contribution(
                    f,
                    (entry.label if entry else f) + ("" if here else " (no data)"),
                    cat,
                    group,
                    round(v, 4) if here else 0.0,
                    round(p, 3),
                    evidence.get(f, []),
                )
            )
    imp_total = sum(cat_imp.values()) or 1.0
    cat_results = [
        CategoryResult(
            cat,
            CATEGORIES.get(cat, cat),
            round(max(-1.0, min(1.0, cat_pts[cat] / 50)), 4) if cat_have.get(cat) else None,
            round(cat_pts[cat], 2),
            round(cat_imp[cat] / imp_total, 4),
            round(cat_have.get(cat, 0.0) / cat_imp[cat], 4) if cat_imp[cat] > 0 else 0.0,
        )
        for cat in CATEGORIES
        if cat in cat_imp
    ]
    coverage = present_imp / imp_total
    abs_sum = sum(abs(p) for p in group_pts.values())
    agreement = abs(sum(group_pts.values())) / abs_sum if abs_sum > 0 else 0.0
    confidence = round(100 * coverage * (0.5 + 0.5 * agreement))
    raw_rating = config.thresholds.rating(composite)
    no_data = all(math.isnan(v) for v in x)
    rating, flags = _apply_rules(security, view, config, raw_rating, confidence, no_data)
    contributions.sort(key=lambda c: abs(c.points), reverse=True)
    return ScoreResult(
        security_id=security.id,
        as_of=as_of,
        composite=composite,
        rating=rating,
        raw_rating=raw_rating,
        confidence=confidence,
        coverage=round(coverage, 4),
        agreement=round(agreement, 4),
        categories=cat_results,
        contributions=contributions,
        flags=flags,
        data_date=view.last_bar_date(),
    )


def _apply_rules(
    security: SecurityRef,
    view: PointInTimeView,
    config: ModelConfig,
    rating: str,
    confidence: int,
    no_data: bool,
) -> tuple[str, list[str]]:
    flags: list[str] = []
    r = config.rules
    if no_data:
        return "Hold", ["No data yet for this stock."]
    if r.min_confidence and confidence < r.min_confidence:
        flags.append(f"Low confidence ({confidence} < {r.min_confidence}): rated Hold.")
        rating = "Hold"
    if r.min_avg_dollar_volume_usd:
        traded = view.avg_traded_value()
        fx = view.usd_per_unit(security.currency)
        if traded is not None and fx is not None and traded * fx < r.min_avg_dollar_volume_usd:
            flags.append(
                f"Thinly traded (about ${traded * fx / 1e6:.1f}M a day, under "
                f"${r.min_avg_dollar_volume_usd / 1e6:.1f}M): rated Hold."
            )
            rating = "Hold"
    if r.earnings_blackout_days and rating in ("Buy", "Strong Buy"):
        nxt = view.next_earnings()
        today = view.as_of.astimezone(TORONTO).date()
        if nxt is not None and (nxt - today).days <= r.earnings_blackout_days:
            flags.append(
                f"Earnings on {nxt.isoformat()}, within {r.earnings_blackout_days} days: "
                "Buy held back to Hold."
            )
            rating = "Hold"
    return rating, flags


def group_label(group: str) -> str:
    g = GROUP_BY_KEY.get(group)
    return g.label if g else group
