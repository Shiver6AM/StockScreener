"""Paper trading engine: one session at a time, same rules as the Backtest Lab."""

from datetime import UTC, date, datetime, timedelta

from stockscreener.backtest.config import StrategyConfig
from stockscreener.paper.engine import (
    AccountState,
    Bar,
    Costs,
    Holding,
    OrderIn,
    ScoreToday,
    Session,
    decide,
    run_session,
)

DAY = date(2026, 3, 2)
OPEN = datetime(2026, 3, 2, 14, 30, tzinfo=UTC)
CLOSE = datetime(2026, 3, 2, 21, 0, tzinfo=UTC)
NO_COSTS = Costs(slippage_bps=0)


def session(
    bars: dict[int, Bar], ccy: dict[int, str] | None = None, usdcad: float = 1.4
) -> Session:
    currency = ccy or {sid: "USD" for sid in bars}

    def rate(c: str, at: datetime) -> float | None:
        return 1.0 if c == "USD" else 1 / usdcad

    return Session(
        DAY,
        "USD",
        bars,
        currency,
        {sid: OPEN for sid in currency},
        {sid: CLOSE for sid in currency},
        rate,
    )


def order(oid: int, sid: int, side: str, qty: float | None, at: datetime) -> OrderIn:
    return OrderIn(oid, sid, side, qty, at)


def test_buy_fills_at_open_only_if_placed_before() -> None:
    st = AccountState(cash=10_000)
    before = order(1, 1, "buy", 10, OPEN - timedelta(hours=1))
    during = order(2, 1, "buy", 5, OPEN + timedelta(minutes=1))
    res = run_session(st, [before, during], session({1: Bar(100, 110, 95, 105)}), NO_COSTS, None, 0)
    assert [f.order_id for f in res.fills] == [1]
    assert res.fills[0].price == 100
    assert [o.id for o in res.still_pending] == [2]
    assert st.cash == 9_000 and st.holdings[1].shares == 10
    assert res.equity == 9_000 + 10 * 105


def test_no_bar_keeps_order_pending() -> None:
    st = AccountState(cash=1_000)
    o = order(1, 2, "buy", 1, OPEN - timedelta(hours=1))
    res = run_session(
        st, [o], session({1: Bar(1, 1, 1, 1)}, {1: "USD", 2: "USD"}), NO_COSTS, None, 0
    )
    assert res.still_pending == [o] and not res.fills


def test_not_enough_cash_and_oversell_rejected() -> None:
    st = AccountState(cash=500)
    res = run_session(
        st,
        [order(1, 1, "buy", 10, OPEN - timedelta(1)), order(2, 1, "sell", 1, OPEN - timedelta(1))],
        session({1: Bar(100, 100, 100, 100)}),
        NO_COSTS,
        None,
        0,
    )
    assert {r.order_id for r in res.rejections} == {1, 2}
    assert st.cash == 500


def test_sell_realizes_profit_after_costs() -> None:
    st = AccountState(cash=0, holdings={1: Holding(1, 10, 1_000, 100, DAY, 100)})
    costs = Costs(commission=5, slippage_bps=100)
    res = run_session(
        st,
        [order(1, 1, "sell", None, OPEN - timedelta(1))],
        session({1: Bar(120, 120, 120, 120)}),
        costs,
        None,
        0,
    )
    f = res.fills[0]
    assert abs(f.price - 118.8) < 1e-9
    assert abs(f.cash_change - (1188 - 5)) < 1e-9
    assert abs((f.realized or 0) - (1183 - 1000)) < 1e-9
    assert 1 not in st.holdings and st.last_exit[1] == 0


def test_cad_stock_in_usd_account_uses_rate_and_fee() -> None:
    st = AccountState(cash=1_000)
    costs = Costs(slippage_bps=0, fx_fee_pct=1.0)
    res = run_session(
        st,
        [order(1, 1, "buy", 10, OPEN - timedelta(1))],
        session({1: Bar(14, 14, 14, 14)}, {1: "CAD"}),
        costs,
        None,
        0,
    )
    # 10 x 14 CAD = 140 CAD = 100 USD, plus 1% conversion
    assert abs(res.fills[0].cash_change + 101) < 1e-9
    assert abs(res.invested - 100) < 1e-9


def test_whole_shares_unless_fractional() -> None:
    st = AccountState(cash=1_000)
    strat = StrategyConfig(max_positions=1)
    run_session(
        st,
        [order(1, 1, "buy", None, OPEN - timedelta(1))],
        session({1: Bar(300, 300, 300, 300)}),
        NO_COSTS,
        strat,
        1_000,
    )
    assert st.holdings[1].shares == 3
    st2 = AccountState(cash=1_000)
    run_session(
        st2,
        [order(1, 1, "buy", None, OPEN - timedelta(1))],
        session({1: Bar(300, 300, 300, 300)}),
        Costs(slippage_bps=0, fractional=True),
        strat,
        1_000,
    )
    assert abs(st2.holdings[1].shares - 1_000 / 300) < 1e-5


def test_split_and_dividend() -> None:
    st = AccountState(cash=0, holdings={1: Holding(1, 10, 1_000, 100, DAY, 100, last_close=100)})
    res = run_session(
        st, [], session({1: Bar(50, 50, 50, 50, dividend=1.0, split_ratio=2.0)}), NO_COSTS, None, 0
    )
    h = st.holdings[1]
    assert h.shares == 20 and h.entry_price == 50
    assert res.dividends[1] == 20.0 and st.cash == 20.0
    assert res.equity == 20 + 20 * 50


def test_stop_loss_and_take_profit() -> None:
    strat = StrategyConfig(stop_loss_pct=10, take_profit_pct=20)
    st = AccountState(
        cash=0,
        holdings={1: Holding(1, 1, 100, 100, DAY, 100), 2: Holding(2, 1, 100, 100, DAY, 100)},
    )
    res = run_session(
        st, [], session({1: Bar(95, 96, 85, 90), 2: Bar(110, 125, 105, 120)}), NO_COSTS, strat, 0
    )
    by = {f.security_id: f for f in res.fills}
    assert by[1].reason == "stop_loss" and by[1].price == 90
    assert by[2].reason == "take_profit" and by[2].price == 120
    assert not st.holdings


def test_stale_price_keeps_last_close() -> None:
    st = AccountState(cash=0, holdings={1: Holding(1, 2, 200, 100, DAY, 100, last_close=101)})
    res = run_session(st, [], session({}, {1: "USD"}), NO_COSTS, None, 0)
    assert res.stale_prices == [1] and res.equity == 202


def scores(**kw: tuple[float, str, int]) -> dict[int, ScoreToday]:
    return {int(k[1:]): ScoreToday(int(k[1:]), *v) for k, v in kw.items()}


def test_decide_exits_and_ranked_entries() -> None:
    strat = StrategyConfig(
        max_positions=2,
        entry_ratings=["Buy", "Strong Buy"],
        exit_ratings=["Sell", "Strong Sell"],
        min_confidence=0,
    )
    st = AccountState(cash=0, holdings={1: Holding(1, 1, 1, 1, DAY, 1)}, sessions_done=1)
    sc = scores(
        s1=(-0.5, "Sell", 50), s2=(0.3, "Buy", 50), s3=(0.6, "Strong Buy", 50), s4=(0.4, "Buy", 50)
    )
    out = decide(st, sc, strat, [], {1, 2, 3, 4})
    assert [(d.security_id, d.side, d.reason) for d in out] == [
        (1, "sell", "rating"),
        (3, "buy", "entry"),
        (4, "buy", "entry"),
    ]


def test_decide_respects_universe_cooldown_and_rebalance() -> None:
    strat = StrategyConfig(
        max_positions=5,
        entry_ratings=["Buy"],
        min_confidence=0,
        reentry_cooldown_sessions=5,
        rebalance_every=2,
    )
    sc = scores(s1=(0.3, "Buy", 50), s2=(0.3, "Buy", 50), s3=(0.3, "Buy", 50))
    st = AccountState(cash=0, sessions_done=1, last_exit={2: 0})
    out = decide(st, sc, strat, [], {1, 2})  # 3 isn't in the universe, 2 is cooling down
    assert [d.security_id for d in out] == [1]
    st.sessions_done = 2  # k = 1: not a rebalance session
    assert decide(st, sc, strat, [], {1, 2}) == []


def test_decide_skips_stocks_with_pending_orders() -> None:
    strat = StrategyConfig(max_positions=1, entry_ratings=["Buy"], min_confidence=0)
    sc = scores(s1=(0.3, "Buy", 50), s2=(0.2, "Buy", 50))
    st = AccountState(cash=0, sessions_done=1)
    pending = [order(9, 1, "buy", None, CLOSE)]
    assert decide(st, sc, strat, pending, {1, 2}) == []  # the only slot is taken by the pending buy
