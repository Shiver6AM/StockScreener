"""Daily news signals per security (score -1 bearish .. +1 bullish).

Only items already public at each session's close count (available_at). Near-duplicates
count once. Each item's weight = link relevance x source weight x author weight x
sentiment confidence (floored at 0.2); muted authors and disabled sources are excluded.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stockscreener.news.events import EVENT_BY_KEY


@dataclass(frozen=True)
class NewsObs:
    available_at: datetime
    sentiment: float
    confidence: float
    weight: float  # relevance x source weight x author weight
    events: tuple[str, ...]
    relevance: float


NEWS_SIGNALS = {
    "news.sentiment_3d": "News sentiment (3 days)",
    "news.sentiment_14d": "News sentiment (14 days)",
    "news.buzz": "News volume vs normal (attention)",
}
NEWS_EVENT_PREFIX = "event.news_"


def _weighted(obs: list[NewsObs]) -> tuple[float | None, int]:
    num = den = 0.0
    for o in obs:
        w = o.weight * max(o.confidence, 0.2)
        num += w * o.sentiment
        den += w
    return (num / den if den > 0 else None), len(obs)


def daily_news_signals(
    obs: list[NewsObs], sessions: list[tuple[date, datetime]]
) -> list[dict[str, object]]:
    """Rows of (date, signal_type, value, score, details) for each session (date, close)."""
    rows: list[dict[str, object]] = []
    ordered = sorted(obs, key=lambda o: o.available_at)
    for d, close in sessions:
        known = [o for o in ordered if o.available_at <= close]
        last3 = [o for o in known if o.available_at > close - timedelta(days=3)]
        last14 = [o for o in known if o.available_at > close - timedelta(days=14)]
        prior30 = [
            o
            for o in known
            if close - timedelta(days=33) < o.available_at <= close - timedelta(days=3)
        ]
        s3, n3 = _weighted(last3)
        s14, n14 = _weighted(last14)
        if s3 is not None:
            rows.append(
                {
                    "date": d,
                    "signal_type": "news.sentiment_3d",
                    "value": round(s3, 4),
                    "score": max(-1.0, min(1.0, s3)),
                    "details": {"items": n3},
                }
            )
        if s14 is not None:
            rows.append(
                {
                    "date": d,
                    "signal_type": "news.sentiment_14d",
                    "value": round(s14, 4),
                    "score": max(-1.0, min(1.0, s14)),
                    "details": {"items": n14},
                }
            )
        if last3:
            normal_3d = max(len(prior30) / 10, 0.5)  # average items per 3 days over prior 30
            ratio = len(last3) / normal_3d
            direction = 0.0 if s3 is None else (1.0 if s3 > 0.05 else -1.0 if s3 < -0.05 else 0.0)
            score = direction * max(0.0, min(1.0, (ratio - 1) / 3))
            rows.append(
                {
                    "date": d,
                    "signal_type": "news.buzz",
                    "value": round(ratio, 3),
                    "score": score,
                    "details": {"items": len(last3)},
                }
            )
    return rows


def news_event_rows(obs: list[NewsObs], session_for: dict[date, date]) -> list[dict[str, object]]:
    """One row per (session date, event type): directional events from relevant items."""
    best: dict[tuple[date, str], dict[str, object]] = {}
    for o in obs:
        if o.relevance < 0.5:
            continue
        d = session_for.get(o.available_at.date())
        if d is None:
            continue
        for key in o.events:
            ev = EVENT_BY_KEY.get(key)
            if ev is None or ev.direction == 0:
                continue
            k = (d, key)
            if k not in best or o.available_at < best[k]["available_at"]:  # type: ignore[operator]
                best[k] = {
                    "date": d,
                    "signal_type": f"{NEWS_EVENT_PREFIX}{key}",
                    "value": o.relevance,
                    "score": ev.direction * 0.6 * o.relevance,
                    "available_at": o.available_at,
                    "details": {"label": f"News: {ev.label}"},
                }
    return list(best.values())
