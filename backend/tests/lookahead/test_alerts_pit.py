"""Alerts never use a fact before it was public (`available_at <= now`)."""

from datetime import UTC, date, datetime, timedelta

from stockscreener.alerts.rules import (
    AlertInputs,
    InsiderBuy,
    InsiderParams,
    NewsHit,
    NewsParams,
    PatternHit,
    PatternParams,
    PumpHit,
    PumpParams,
    RatingChangeParams,
    RuleSpec,
    ScoreCrossParams,
    ScorePair,
    ScorePoint,
    evaluate_all,
)

NOW = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=1)  # public one minute after "now"
D = date(2026, 12, 4)


def _inputs(at: datetime) -> AlertInputs:
    prev = ScorePoint(date(2026, 12, 3), 50, "Hold", NOW - timedelta(days=1))
    return AlertInputs(
        scores={1: [ScorePair(1, "S1", ScorePoint(D, 80, "Strong Buy", at), prev)]},
        patterns=[PatternHit(1, "S1", "golden_cross", D, at)],
        insider_buys=[InsiderBuy(1, "S1", "a", "X", "CEO", 10_000, 50.0, at)],
        news=[NewsHit(1, "S1", 1, "S1 beats", "u", ("earnings_beat",), 1.0, at)],
        pumps=[PumpHit(1, "S1", D, 0.9, 0.0, at)],
    )


RULES = [
    RuleSpec(1, "rating_change", RatingChangeParams(profile_id=1), frozenset({1})),
    RuleSpec(2, "score_cross", ScoreCrossParams(profile_id=1, threshold=70), frozenset({1})),
    RuleSpec(3, "pattern", PatternParams(), frozenset({1})),
    RuleSpec(4, "insider_buying", InsiderParams(), frozenset({1})),
    RuleSpec(5, "news_event", NewsParams(), frozenset({1})),
    RuleSpec(6, "pump_warning", PumpParams(), frozenset({1})),
]


def test_future_facts_never_alert() -> None:
    assert evaluate_all(RULES, _inputs(LATER), NOW, D) == []


def test_same_facts_alert_once_public() -> None:
    kinds = {c.kind for c in evaluate_all(RULES, _inputs(NOW), NOW, D)}
    assert kinds == {r.kind for r in RULES}
