"""Social signals (Phase 6) never use information from after the moment they describe."""

from datetime import UTC, date, datetime, timedelta

from stockscreener.ingestion.social_signals import CredibilityHistory
from stockscreener.social.credibility import Call, credibility, outcomes
from stockscreener.social.signals import SocialObs, daily_social_signals

CLOSE = datetime(2026, 11, 6, 21, tzinfo=UTC)


def _obs(at: datetime, sent: float, acct: float = 1.0) -> SocialObs:
    return SocialObs(at, sent, 0.9, 1.0, 0.0, acct)


def test_posts_after_the_close_do_not_count() -> None:
    past = [_obs(CLOSE - timedelta(hours=h), 0.6) for h in (1, 5, 30, 80, 200)]
    future = [
        _obs(CLOSE + timedelta(seconds=1), -1.0, 0.1),
        _obs(CLOSE + timedelta(days=1), -1.0, 0.1),
    ] * 10
    day = [(date(2026, 11, 6), CLOSE)]
    assert daily_social_signals(past, day) == daily_social_signals(past + future, day)


def test_credibility_uses_only_completed_outcomes() -> None:
    t0 = datetime(2026, 1, 5, 21, tzinfo=UTC)
    days = [t0 + timedelta(days=i) for i in range(12)]
    flat = [(d, 100.0) for d in days]
    calls = [Call("a", 1, t0 - timedelta(hours=1), 1), Call("a", 1, days[3], 1)]
    as_of = days[6]  # the first call's 5 sessions ended at days[5]; the second's hasn't
    up = [(d, 100.0 * (1.1 if i >= 6 else 1.0)) for i, d in enumerate(days)]
    down = [(d, 100.0 * (0.9 if i >= 6 else 1.0)) for i, d in enumerate(days)]
    # what happens after as_of (up or down) can't change the record at as_of
    a = credibility(outcomes(calls, {1: up}, {1: flat}), as_of)
    b = credibility(outcomes(calls, {1: down}, {1: flat}), as_of)
    assert a == b and a["a"].calls == 1


def test_entry_is_the_first_close_after_the_post() -> None:
    t0 = datetime(2026, 1, 5, 21, tzinfo=UTC)
    series = [(t0 + timedelta(days=i), 100.0 + i) for i in range(10)]
    flat = [(d, 100.0) for d, _ in series]
    # posted one second after day 0's close: entry is day 1's close (101), exit day 6 (106)
    out = outcomes([Call("a", 1, t0 + timedelta(seconds=1), 1)], {1: series}, {1: flat})
    assert abs(out[0].excess - (106 / 101 - 1)) < 1e-12


def test_credibility_weight_known_at_the_time() -> None:
    snap = datetime(2026, 11, 8, 12, tzinfo=UTC)
    hist = CredibilityHistory([("author", 7, snap, 2.0), ("author", 7, snap + timedelta(7), 0.5)])
    assert hist.weight("author", 7, snap - timedelta(seconds=1)) == 1.0  # not yet scored
    assert hist.weight("author", 7, snap) == 2.0
    assert hist.weight("author", 7, snap + timedelta(days=3)) == 2.0
    assert hist.weight("author", 7, snap + timedelta(days=8)) == 0.5
    assert hist.weight("author", 8, snap) == 1.0 and hist.weight("author", None, snap) == 1.0
