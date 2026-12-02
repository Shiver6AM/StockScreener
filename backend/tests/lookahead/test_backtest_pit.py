"""Look-ahead-bias suite for backtests (CLAUDE.md rule 1).

A backtest decides at each session's close using only what was public by then, and trades at
the next session's open. These tests change everything published after a cut-off date
(prices, news, FX rates, earnings dates, benchmark) and require every score, order and
equity value up to the cut-off to stay exactly the same.
"""

from datetime import date, timedelta

import polars as pl
import pytest

from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.events import event_study, rating_events
from stockscreener.markets import Market, sessions
from stockscreener.scoring.config import long_term_default, swing_default
from tests.backtest_helpers import BT_END, BT_START, World, perturbed, prepare_all, run, world

CUTS = [date(2023, 4, 12), date(2023, 10, 31), date(2024, 2, 15)]


def _orders_until(res, cut: date):  # type: ignore[no-untyped-def]
    return [
        (o.decision_date, o.security_id, o.side, o.reason)
        for o in res.orders
        if o.decision_date <= cut
    ]


def _equity_until(res, cut: date):  # type: ignore[no-untyped-def]
    return [(p.date, round(p.equity, 6)) for p in res.equity if p.date <= cut]


@pytest.mark.parametrize("cut", CUTS)
def test_future_data_never_changes_past_scores_orders_or_equity(cut: date) -> None:
    w = world()
    for cfg in (swing_default(), long_term_default()):
        prepared, res = run(w, config=cfg)
        assert res.orders, "the scenario should trade"
        for seed in (1, 2):
            p2, res2 = run(perturbed(w, cut, seed), config=cfg)
            for a, b in zip(prepared, p2, strict=True):
                n = sum(1 for d in a.scores.dates if d <= cut)
                assert a.scores.dates[:n] == b.scores.dates[:n]
                assert list(a.scores.composite[:n]) == list(b.scores.composite[:n])
                assert a.scores.ratings[:n] == b.scores.ratings[:n]
            assert _orders_until(res, cut) == _orders_until(res2, cut)
            assert _equity_until(res, cut) == _equity_until(res2, cut)


def test_orders_fill_at_the_next_sessions_open() -> None:
    strategy = StrategyConfig(min_confidence=0, max_positions=3, slippage_bps=25)
    prepared, res = run(world(), strategy=strategy)
    by_id = {p.ref.id: p for p in prepared}
    assert res.trades
    for t in res.trades:
        assert t.entry_date > t.signal_date
        days = sessions(Market(by_id[t.security_id].ref.market), t.signal_date, t.entry_date)
        assert days[1] == t.entry_date  # the very next session, not later and not the same day
        prices = by_id[t.security_id].prices
        i = prices.index[t.entry_date]
        assert t.entry_price == pytest.approx(prices.open[i] * 1.0025)


def test_universe_membership_is_point_in_time() -> None:
    strategy = StrategyConfig(
        min_confidence=0, max_positions=4, entry_ratings=["Strong Buy", "Buy", "Hold"]
    )
    _, res = run(world(), strategy=strategy)
    buys = [o for o in res.orders if o.side == "buy"]
    assert any(o.security_id == 3 for o in buys)
    assert all(o.decision_date >= date(2023, 6, 1) for o in buys if o.security_id == 3)
    assert all(o.decision_date < date(2024, 3, 1) for o in buys if o.security_id == 2)


def test_missing_prices_exit_only_after_several_sessions_without_data() -> None:
    w = world()
    halted, delisted = date(2023, 9, 5), date(2023, 11, 15)
    for inp in w.inputs:
        if inp.ref.id == 1:  # a 3-session halt, then trading resumes
            gap = sessions(Market.US, halted, halted + timedelta(days=5))[:3]
            inp.bars = inp.bars.filter(~pl.col("date").is_in(gap))
        if inp.ref.id == 2:  # prices stop for good
            inp.bars = inp.bars.filter(pl.col("date") <= delisted)
    strategy = StrategyConfig(
        min_confidence=0,
        max_positions=4,
        entry_ratings=["Strong Buy", "Buy", "Hold"],
        exit_ratings=[],
        stop_loss_pct=None,
        max_hold_sessions=None,
    )
    _, res = run(w, strategy=strategy)
    data_exits = [t for t in res.trades if t.exit_reason == "no_data"]
    assert all(t.security_id == 2 for t in data_exits)
    assert data_exits, "the delisted stock should be closed out"
    t = data_exits[0]
    later = sessions(Market.US, delisted, t.exit_date)
    assert len(later) - 1 >= 5  # decided only after 5 sessions with no price
    last_close = next(inp for inp in w.inputs if inp.ref.id == 2).bars.get_column("close")[-1]
    assert t.exit_price == pytest.approx(last_close * (1 - 0.001))


def test_fx_rate_published_after_the_close_is_not_used_that_day() -> None:
    w = world()
    _, res = run(w)
    cut = date(2023, 10, 31)
    w2 = World(
        w.inputs,
        w.benchmarks,
        # the rate *dated* `cut` changes (it's published at 17:00, after the close)
        [f if f.date != cut else type(f)(f.date, 5.0, f.available_at) for f in w.fx],
        w.membership,
    )
    _, res2 = run(w2)
    assert _equity_until(res, cut) == _equity_until(res2, cut)
    nxt = next(p for p in res.equity if p.date > cut).date
    # a USD stock is held over that night, so the next day's value uses the new rate
    assert any(
        t.currency == "USD" and t.entry_date <= cut and (t.exit_date or cut) > nxt
        for t in res.trades
    )
    assert _equity_until(res, nxt) != _equity_until(res2, nxt)


def test_event_study_detects_events_with_only_past_data() -> None:
    w = world()
    cfg = swing_default()
    cut = date(2023, 10, 31)
    base = prepare_all(w, cfg)
    other = prepare_all(perturbed(w, cut, 5), cfg)
    for a, b in zip(base, other, strict=True):
        ea = [e for e in a.events if e.date <= cut]
        eb = [e for e in b.events if e.date <= cut]
        assert ea == eb
        ra = [e for e in rating_events(a.scores) if e.date <= cut]
        rb = [e for e in rating_events(b.scores) if e.date <= cut]
        assert ra == rb
    # forward returns start at the next open, so an event's own close can't be traded
    study = event_study(
        base, {m: None for m in ("US", "TSX")}, ["rating:Strong Buy"], [1, 5], BT_START, BT_END
    )
    for row in study["types"]:
        for occ in row["recent"]:
            assert occ["entry_date"] > occ["date"]
