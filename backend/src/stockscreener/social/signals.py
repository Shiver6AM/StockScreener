"""Daily social signals per security (score -1 bearish .. +1 bullish).

Only posts public by each session's close count. Each post's weight = link relevance x
community weight x account weight (credibility as known at that close, or the admin's
override) x (1 - spam score); posts with a spam score of 0.7 or more, muted accounts and
disabled communities don't count.

- social.sentiment_3d / social.sentiment_7d: weighted tone of posts in the last 3 / 7 days;
- social.buzz: posts in the last 3 days vs the normal rate over the 30 days before, signed
  by the tone (lots of bullish chatter = positive);
- social.pump_risk: 0 to -1, a warning: a burst of bullish mentions (at least 3x normal and
  5 posts) mostly from flagged posts or low-credibility accounts.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stockscreener.social.spam import FLAGGED_AT, IGNORE_AT

SOCIAL_SIGNALS = {
    "social.sentiment_3d": "Social sentiment (3 days)",
    "social.sentiment_7d": "Social sentiment (7 days)",
    "social.buzz": "Social chatter vs normal",
    "social.pump_risk": "Pump warning (hype from doubtful accounts)",
}
LOW_CRED_WEIGHT = 0.75  # account weight below this = low credibility
MIN_PUMP_POSTS = 5


@dataclass(frozen=True)
class SocialObs:
    available_at: datetime
    sentiment: float
    confidence: float
    weight: float  # relevance x community weight x account weight (before spam)
    spam: float  # 0..1
    account_weight: float


def _weighted(obs: list[SocialObs]) -> float | None:
    num = den = 0.0
    for o in obs:
        if o.spam >= IGNORE_AT:
            continue
        w = o.weight * (1 - o.spam) * max(o.confidence, 0.2)
        num += w * o.sentiment
        den += w
    return num / den if den > 0 else None


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def daily_social_signals(
    obs: list[SocialObs], sessions: list[tuple[date, datetime]]
) -> list[dict[str, object]]:
    """Rows of (date, signal_type, value, score, details) for each session (date, close)."""
    rows: list[dict[str, object]] = []
    ordered = sorted(obs, key=lambda o: o.available_at)
    for d, close in sessions:
        known = [o for o in ordered if o.available_at <= close]
        last3 = [o for o in known if o.available_at > close - timedelta(days=3)]
        last7 = [o for o in known if o.available_at > close - timedelta(days=7)]
        prior30 = [
            o
            for o in known
            if close - timedelta(days=33) < o.available_at <= close - timedelta(days=3)
        ]
        s3, s7 = _weighted(last3), _weighted(last7)
        for key, s, n in (
            ("social.sentiment_3d", s3, len(last3)),
            ("social.sentiment_7d", s7, len(last7)),
        ):
            if s is not None:
                rows.append(
                    {
                        "date": d,
                        "signal_type": key,
                        "value": round(s, 4),
                        "score": _clip(s),
                        "details": {"posts": n},
                    }
                )
        if not last3:
            continue
        normal_3d = max(len(prior30) / 10, 0.5)
        ratio = len(last3) / normal_3d
        direction = 0.0 if s3 is None else (1.0 if s3 > 0.05 else -1.0 if s3 < -0.05 else 0.0)
        rows.append(
            {
                "date": d,
                "signal_type": "social.buzz",
                "value": round(ratio, 3),
                "score": direction * max(0.0, min(1.0, (ratio - 1) / 3)),
                "details": {"posts": len(last3)},
            }
        )
        doubtful = [o for o in last3 if o.spam >= FLAGGED_AT or o.account_weight < LOW_CRED_WEIGHT]
        share = len(doubtful) / len(last3)
        raw_tone = sum(o.sentiment for o in last3) / len(last3)
        risk = 0.0
        if len(last3) >= MIN_PUMP_POSTS and ratio >= 3 and raw_tone > 0.05 and share >= 0.5:
            risk = min(1.0, (ratio - 2) / 6) * min(1.0, share / 0.8)
        rows.append(
            {
                "date": d,
                "signal_type": "social.pump_risk",
                "value": round(share, 3),
                "score": -round(risk, 4),
                "details": {"posts": len(last3), "doubtful": len(doubtful)},
            }
        )
    return rows
