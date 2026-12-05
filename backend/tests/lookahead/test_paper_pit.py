"""Paper trading never trades on information it didn't have yet.

- An order fills only at an open that comes after it was placed (no same-bar fills).
- Conversions use the rate known at the moment of the fill, not a later one.
- Model decisions use only the scores they are handed (the service hands it the session's
  scores public by that close; `test_paper_flow` checks a later score is ignored).
"""

from datetime import UTC, date, datetime, timedelta

from stockscreener.backtest.config import StrategyConfig
from stockscreener.paper.engine import (
    AccountState,
    Bar,
    Costs,
    OrderIn,
    ScoreToday,
    Session,
    decide,
    run_session,
)

DAY = date(2026, 3, 2)
OPEN = datetime(2026, 3, 2, 14, 30, tzinfo=UTC)
CLOSE = datetime(2026, 3, 2, 21, 0, tzinfo=UTC)


def _session(rates: list[tuple[datetime, float]]) -> Session:
    def rate(ccy: str, at: datetime) -> float | None:
        if ccy == "USD":
            return 1.0
        known = [r for t, r in rates if t <= at]
        return known[-1] if known else None

    return Session(DAY, "USD", {1: Bar(10, 12, 9, 11)}, {1: "CAD"}, {1: OPEN}, {1: CLOSE}, rate)


def test_order_at_or_after_open_waits_for_next_session() -> None:
    for placed in (OPEN, OPEN + timedelta(seconds=1), CLOSE):
        st = AccountState(cash=1_000)
        res = run_session(
            st,
            [OrderIn(1, 1, "buy", 1, placed)],
            _session([(OPEN - timedelta(days=1), 0.7)]),
            Costs(),
            None,
            0,
        )
        assert not res.fills and len(res.still_pending) == 1


def test_fill_uses_rate_known_at_the_open() -> None:
    st = AccountState(cash=1_000)
    later = [(OPEN - timedelta(days=1), 0.7), (OPEN + timedelta(minutes=1), 0.9)]
    res = run_session(
        st,
        [OrderIn(1, 1, "buy", 10, OPEN - timedelta(hours=1))],
        _session(later),
        Costs(slippage_bps=0),
        None,
        0,
    )
    assert res.fills[0].fx_rate == 0.7


def test_no_rate_yet_means_no_fill() -> None:
    st = AccountState(cash=1_000)
    future_only = [(OPEN + timedelta(hours=1), 0.7)]
    res = run_session(
        st,
        [OrderIn(1, 1, "buy", 1, OPEN - timedelta(hours=1))],
        _session(future_only),
        Costs(),
        None,
        0,
    )
    assert not res.fills and res.rejections[0].reason == "no exchange rate yet"


def test_decisions_only_from_given_scores() -> None:
    strat = StrategyConfig(entry_ratings=["Buy"], min_confidence=0, max_positions=3)
    st = AccountState(cash=0, sessions_done=1)
    today = {1: ScoreToday(1, 70, "Buy", 80)}
    out = decide(st, today, strat, [], {1, 2})
    assert [d.security_id for d in out] == [1]  # 2 has no score today: never bought
