"""Look-ahead-bias suite for scoring: data that wasn't public at `as_of` must never matter.

These must always pass (CLAUDE.md rule 1). Each test adds "future" data in every form
(signals, events, news, prices, FX, earnings dates) and checks the score is unchanged.
"""

import random
from datetime import date, timedelta

from stockscreener.scoring.config import long_term_default, swing_default
from stockscreener.scoring.engine import score
from stockscreener.scoring.pit import EarningsObs, FxObs, PitData, SignalObs
from tests.ml_helpers import ml_config
from tests.scoring_helpers import SEC, bars, close_of, days, event, full_data, news

END = date(2026, 11, 20)
AS_OF = close_of(END)


def _base() -> PitData:
    b = full_data(END)
    ds = days(END, 30)
    return PitData(
        SEC,
        signals=[
            *b.signals,
            event("event.breakout_20d", ds[-3], 0.8),
            event("event.news_upgrade", ds[-2], 0.6),
        ],
        news=[news(i, AS_OF - timedelta(hours=3 * i + 1), 0.4 - 0.1 * i) for i in range(6)],
        bars=b.bars,
        fx=b.fx,
        earnings=[EarningsObs(END + timedelta(days=30), AS_OF - timedelta(days=1))],
    )


def _with_future(data: PitData, seed: int) -> PitData:
    rnd = random.Random(seed)  # noqa: S311 (test data)
    later = [END + timedelta(days=k) for k in range(1, 15)]
    fut_sigs = [
        SignalObs(s.signal_type, d, rnd.uniform(-1, 1), None, close_of(d))
        for s in data.signals[:40]
        for d in later[:3]
    ]
    # a row dated today but only published after the close (e.g. a late re-computation)
    fut_sigs.append(SignalObs("trend.adx", END, -1.0, None, AS_OF + timedelta(seconds=1)))
    fut_sigs += [
        event("event.death_cross", later[0], -1.0),
        event("event.news_downgrade", later[1], -0.6),
    ]
    fut_news = [
        news(100 + i, AS_OF + timedelta(minutes=1 + 90 * i), rnd.uniform(-1, 1)) for i in range(10)
    ]
    return PitData(
        SEC,
        signals=[*data.signals, *fut_sigs],
        news=[*data.news, *fut_news],
        bars=[*data.bars, *bars(later, close=1.0, volume=1)],
        fx=[*data.fx, *[FxObs(d, 9.9, close_of(d)) for d in later]],
        # an earnings date 3 days out that wasn't announced until after as_of
        earnings=[*data.earnings, EarningsObs(END + timedelta(days=3), AS_OF + timedelta(hours=1))],
    )


def test_future_data_never_changes_a_score() -> None:
    base = _base()
    for cfg in (swing_default(), long_term_default(), ml_config()):  # (A3: a tree model too)
        expected = score(SEC, AS_OF, base.view(AS_OF), cfg).to_dict()
        for seed in range(5):
            fut = _with_future(base, seed)
            assert score(SEC, AS_OF, fut.view(AS_OF), cfg).to_dict() == expected


def test_view_hides_everything_after_as_of() -> None:
    fut = _with_future(_base(), 1)
    v = fut.view(AS_OF)
    assert all(n.available_at <= AS_OF for n in v.news(AS_OF - timedelta(days=400)))
    assert v.last_bar_date() == END
    assert v.usd_per_unit("CAD") == 1 / 1.4
    assert v.next_earnings() == END + timedelta(days=30)  # the late-announced date is hidden
    latest = v.latest_signal("trend.adx", timedelta(days=7))
    assert latest is not None and latest.available_at <= AS_OF and latest.score != -1.0
    assert all(
        e.available_at <= AS_OF
        for e in v.events(["event.death_cross", "event.news_downgrade"], AS_OF - timedelta(days=99))
    )
    assert not v.events(["event.death_cross"], AS_OF - timedelta(days=99))


def test_news_after_the_close_counts_for_the_next_session() -> None:
    late = PitData(SEC, news=[news(1, AS_OF + timedelta(minutes=1), 0.9)], bars=_base().bars)
    assert late.view(AS_OF).news(AS_OF - timedelta(days=3)) == []
    nxt = close_of(END + timedelta(days=3))  # Monday close
    assert len(late.view(nxt).news(nxt - timedelta(days=4))) == 1


def test_history_equals_live_score_on_each_day() -> None:
    """A score-history point for day D must equal the score computed live at D's close."""
    fut = _with_future(_base(), 7)
    for d in days(END, 5):
        as_of = close_of(d)
        only_known = PitData(
            SEC,
            signals=[s for s in fut.signals if s.available_at <= as_of],
            news=[n for n in fut.news if n.available_at <= as_of],
            bars=[b for b in fut.bars if b.available_at <= as_of],
            fx=[f for f in fut.fx if f.available_at <= as_of],
            earnings=[e for e in fut.earnings if e.known_at <= as_of],
        )
        cfg = swing_default()
        assert (
            score(SEC, as_of, fut.view(as_of), cfg).to_dict()
            == score(SEC, as_of, only_known.view(as_of), cfg).to_dict()
        )


def test_earnings_dates_count_as_known_only_shortly_before() -> None:
    from stockscreener.scoring.pit import EARNINGS_DATE_KNOWN_DAYS, earnings_known_at

    d = date(2026, 6, 15)
    known = earnings_known_at(d, "reported", None)
    assert known.date() == d - timedelta(days=EARNINGS_DATE_KNOWN_DAYS)
