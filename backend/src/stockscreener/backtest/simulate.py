"""Day-by-day portfolio simulation (long only).

Each session: (1) orders decided at the previous close fill at today's open (sells first,
then buys), (2) stops and profit targets are checked against today's range, (3) positions
are valued at the close, (4) exits and new buys are decided from today's scores, to fill at
the next open. Prices are dividend-adjusted (total return). Cash is held in the base
currency; a stock in another currency is converted with the Bank of Canada rate published
before that moment (the previous business day's), plus an optional conversion fee.
"""

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

from stockscreener.backtest import risk
from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.history import CAT_KEYS, PriceSeries, ScoreSeries
from stockscreener.markets import MARKETS, Market, session_close_utc, sessions
from stockscreener.scoring.pit import FxObs, SecurityRef

MISSING_SESSIONS_EXIT = 5  # no price for this many sessions in a row: closed at last price


class FxTable:
    def __init__(self, obs: list[FxObs]) -> None:
        self.obs = sorted(obs, key=lambda f: f.available_at)
        self.keys = [f.available_at for f in self.obs]

    def usdcad(self, at: datetime) -> float | None:
        i = bisect_right(self.keys, at)
        return self.obs[i - 1].usdcad if i else None

    def rate(self, frm: str, to: str, at: datetime) -> float | None:
        """Units of `to` per unit of `frm`, as known at `at`."""
        if frm == to:
            return 1.0
        r = self.usdcad(at)
        if r is None:
            return None
        if frm == "USD" and to == "CAD":
            return r
        if frm == "CAD" and to == "USD":
            return 1.0 / r
        return None


@dataclass
class SimSecurity:
    ref: SecurityRef
    label: str
    prices: PriceSeries
    scores: ScoreSeries
    membership: list[tuple[date, date | None]] | None = None  # None = always eligible
    sector: str | None = None  # for the per-sector limit (A2)

    def member(self, d: date) -> bool:
        if self.membership is None:
            return True
        return any(a <= d and (b is None or d < b) for a, b in self.membership)


@dataclass(frozen=True)
class Order:
    decision_date: date
    security_id: int
    side: str  # buy | sell
    reason: str


@dataclass
class Trade:
    security_id: int
    symbol: str
    market: str
    currency: str
    signal_date: date
    entry_date: date
    entry_price: float
    shares: float
    cost_base: float
    entry_score: float
    entry_rating: str
    entry_confidence: int
    entry_categories: dict[str, float | None]
    entry_top_group: str | None
    exit_signal_date: date | None = None
    exit_date: date | None = None
    exit_price: float | None = None
    proceeds_base: float | None = None
    exit_reason: str | None = None
    hold_sessions: int = 0

    @property
    def pnl_base(self) -> float:
        return (self.proceeds_base or 0.0) - self.cost_base

    @property
    def return_pct(self) -> float:
        return 100 * ((self.proceeds_base or 0.0) / self.cost_base - 1) if self.cost_base else 0.0

    @property
    def price_return_pct(self) -> float:
        if not self.exit_price or not self.entry_price:
            return 0.0
        return 100 * (self.exit_price / self.entry_price - 1)


@dataclass
class EquityPoint:
    date: date
    equity: float
    cash: float
    invested: float
    positions: int
    benchmark: float | None
    # the same universe held in equal amounts, rebalanced daily, no costs: a like-for-like
    # yardstick (the strategy is equal-weight too; SPY/XIU weight by company size)
    benchmark_ew: float | None = None


@dataclass
class SimResult:
    equity: list[EquityPoint]
    trades: list[Trade]
    orders: list[Order]
    benchmark_market: str
    base_currency: str
    fx_missing: bool = False
    costs: dict[str, float] = field(default_factory=dict)
    # buy orders that couldn't be filled, by reason (no_price, no_fx, no_cash)
    unfilled: dict[str, int] = field(default_factory=dict)


@dataclass
class _Pos:
    trade: Trade
    last_close: float
    peak: float
    held: int = 0
    missing: int = 0


@dataclass
class _Pending:
    side: str
    decision_date: date
    reason: str


@dataclass
class _State:
    cash: float
    positions: dict[int, _Pos] = field(default_factory=dict)
    pending: dict[int, _Pending] = field(default_factory=dict)
    last_exit: dict[int, int] = field(default_factory=dict)
    trades: list[Trade] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
    fx_missing: bool = False
    unfilled: dict[str, int] = field(default_factory=dict)
    # what trading cost, in the base currency
    costs: dict[str, float] = field(
        default_factory=lambda: {"commission": 0.0, "slippage": 0.0, "fx_fee": 0.0}
    )


def _ew_return(
    securities: list[SimSecurity],
    d: date,
    open_m: set[str],
    rate: Callable[[str, date, str], float],
) -> float:
    """Average one-session return (in the base currency) of the universe members trading on
    `d`: an equal-weight index of the same stocks the strategy picks from. Reporting only."""
    rets = []
    for s in securities:
        if s.ref.market not in open_m or not s.member(d):
            continue
        i = s.prices.index.get(d)
        if i is None or i == 0:
            continue
        p0, p1 = float(s.prices.close[i - 1]), float(s.prices.close[i])
        if not (math.isfinite(p0) and math.isfinite(p1)) or p0 <= 0 or p1 <= 0:
            continue  # a missing price must not poison the whole series
        ccy, m = s.ref.currency, s.ref.market
        f0, f1 = rate(ccy, s.prices.dates[i - 1], m), rate(ccy, d, m)
        r = p1 * f1 / (p0 * f0) - 1
        if math.isfinite(r):
            rets.append(r)
    return float(sum(rets) / len(rets)) if rets else 0.0


def simulate(
    securities: list[SimSecurity],
    benchmarks: dict[str, PriceSeries],
    fx: FxTable,
    strategy: StrategyConfig,
    start: date,
    end: date,
    base_currency: str = "CAD",
) -> SimResult:
    st = _State(cash=strategy.initial_capital)
    if strategy.us_dividend_withholding_pct > 0:
        st.costs["withholding"] = 0.0
    sector_of = {s.ref.id: s.sector for s in securities}
    by_id = {s.ref.id: s for s in securities}
    markets = sorted({s.ref.market for s in securities}) or ["US"]
    market_days = {m: set(sessions(m, start, end)) for m in markets}
    all_days = sorted(set().union(*market_days.values()))
    bench_market = max(markets, key=lambda m: sum(1 for s in securities if s.ref.market == m))
    bench = benchmarks.get(bench_market)
    bench_ccy = MARKETS[Market(bench_market)].currency
    bench_units: float | None = None
    ew_value = strategy.initial_capital
    slip = strategy.slippage_bps / 10_000
    fee = strategy.fx_fee_pct / 100
    prev_equity = strategy.initial_capital
    curve: list[EquityPoint] = []

    def rate(ccy: str, d: date, market: str) -> float:
        r = fx.rate(ccy, base_currency, session_close_utc(market, d))
        if r is None:
            st.fx_missing = True
            return 1.0
        return r

    def to_base(amount: float, sec: SimSecurity, d: date) -> float:
        v = amount * rate(sec.ref.currency, d, sec.ref.market)
        return v * (1 - fee) if sec.ref.currency != base_currency else v

    def close_position(sid: int, d: date, price: float, reason: str, signal: date, k: int) -> None:
        pos = st.positions.pop(sid)
        sec = by_id[sid]
        t = pos.trade
        t.exit_signal_date, t.exit_date, t.exit_price, t.exit_reason = signal, d, price, reason
        t.hold_sessions = pos.held
        t.proceeds_base = to_base(t.shares * price, sec, d) - strategy.commission
        gross = t.shares * price * rate(sec.ref.currency, d, sec.ref.market)
        st.costs["commission"] += strategy.commission
        st.costs["slippage"] += gross * slip / (1 - slip) if slip < 1 else 0.0
        if sec.ref.currency != base_currency:
            st.costs["fx_fee"] += gross * fee
        st.cash += t.proceeds_base
        st.trades.append(t)
        st.last_exit[sid] = k

    for k, d in enumerate(all_days):
        open_m = {m for m in markets if d in market_days[m]}

        # 1. fills at the open: sells, then buys
        for sid, p in sorted(st.pending.items()):
            sec = by_id[sid]
            if p.side != "sell" or sec.ref.market not in open_m or sid not in st.positions:
                continue
            i = sec.prices.index.get(d)
            if i is None:
                continue  # no trading today (halt): try again next session
            del st.pending[sid]
            close_position(
                sid, d, float(sec.prices.open[i]) * (1 - slip), p.reason, p.decision_date, k
            )
        for sid, p in sorted(st.pending.items()):
            sec = by_id[sid]
            if p.side != "buy" or sec.ref.market not in open_m:
                continue
            del st.pending[sid]
            i = sec.prices.index.get(d)
            budget = risk.budget(strategy, prev_equity, st.cash)
            r = fx.rate(base_currency, sec.ref.currency, session_close_utc(sec.ref.market, d))
            if i is None or r is None or budget <= strategy.commission * 2 or budget <= 1.0:
                why = "no_price" if i is None else "no_fx" if r is None else "no_cash"
                st.unfilled[why] = st.unfilled.get(why, 0) + 1
                continue
            net = budget - strategy.commission
            st.costs["commission"] += strategy.commission
            if sec.ref.currency != base_currency:
                st.costs["fx_fee"] += net * fee
                net *= 1 - fee
            st.costs["slippage"] += net * slip / (1 + slip)
            price = float(sec.prices.open[i]) * (1 + slip)
            di = sec.scores.index[p.decision_date]
            sc = sec.scores
            trade = Trade(
                security_id=sid,
                symbol=sec.label,
                market=sec.ref.market,
                currency=sec.ref.currency,
                signal_date=p.decision_date,
                entry_date=d,
                entry_price=price,
                shares=net * r / price,
                cost_base=budget,
                entry_score=float(sc.composite[di]),
                entry_rating=sc.ratings[di],
                entry_confidence=int(sc.confidence[di]),
                entry_categories={
                    c: (None if v != v else round(float(v), 4))
                    for c, v in zip(CAT_KEYS, sc.cat_score[di], strict=True)
                },
                entry_top_group=sc.top_group[di],
            )
            st.cash -= budget
            st.positions[sid] = _Pos(trade, last_close=price, peak=price)

        # 2. stops and targets during the session
        for sid in sorted(st.positions):
            sec, pos = by_id[sid], st.positions[sid]
            i = sec.prices.index.get(d)
            if sec.ref.market not in open_m or i is None:
                continue
            o, hi, lo = (
                float(sec.prices.open[i]),
                float(sec.prices.high[i]),
                float(sec.prices.low[i]),
            )
            stop, why = None, ""
            if strategy.stop_loss_pct:
                stop, why = pos.trade.entry_price * (1 - strategy.stop_loss_pct / 100), "stop_loss"
            if strategy.trailing_stop_pct:
                trail = pos.peak * (1 - strategy.trailing_stop_pct / 100)
                if stop is None or trail > stop:
                    stop, why = trail, "trailing_stop"
            if stop is not None and lo <= stop:
                st.pending.pop(sid, None)
                st.orders.append(Order(d, sid, "sell", why))
                close_position(sid, d, min(o, stop) * (1 - slip), why, d, k)
                continue
            if strategy.take_profit_pct:
                target = pos.trade.entry_price * (1 + strategy.take_profit_pct / 100)
                if hi >= target:
                    st.pending.pop(sid, None)
                    st.orders.append(Order(d, sid, "sell", "take_profit"))
                    close_position(sid, d, max(o, target) * (1 - slip), "take_profit", d, k)

        # 3. the close: value everything
        for sid in sorted(st.positions):
            sec, pos = by_id[sid], st.positions[sid]
            if sec.ref.market not in open_m:
                continue
            i = sec.prices.index.get(d)
            if i is None:
                pos.missing += 1
                if pos.missing >= MISSING_SESSIONS_EXIT:
                    st.pending.pop(sid, None)
                    st.orders.append(Order(d, sid, "sell", "no_data"))
                    close_position(sid, d, pos.last_close * (1 - slip), "no_data", d, k)
                continue
            pos.missing = 0
            pos.held += 1
            dy = sec.prices.div_yield
            if dy is not None and i > 0 and dy[i] > 0:
                # tax withheld on the dividend (the adjusted prices include all of it)
                paid = pos.trade.shares * float(sec.prices.close[i - 1]) * float(dy[i])
                paid *= rate(sec.ref.currency, d, sec.ref.market)
                tax = risk.withheld(strategy, sec.ref.market, paid)
                if tax:
                    st.cash -= tax
                    st.costs["withholding"] += tax
            pos.last_close = float(sec.prices.close[i])
            pos.peak = max(pos.peak, pos.last_close)
        invested = sum(
            p.trade.shares * p.last_close * rate(by_id[sid].ref.currency, d, by_id[sid].ref.market)
            for sid, p in st.positions.items()
        )
        equity = st.cash + invested
        bvalue = None
        if bench is not None:
            bi = bench.last_index_on_or_before(d)
            if bi is not None:
                bv = float(bench.close[bi]) * rate(bench_ccy, d, bench_market)
                if bench_units is None:
                    bench_units = strategy.initial_capital / bv
                bvalue = bench_units * bv
        if k > 0:
            ew_value *= 1 + _ew_return(securities, d, open_m, rate)
        curve.append(EquityPoint(d, equity, st.cash, invested, len(st.positions), bvalue, ew_value))

        # 4. decisions at the close, filled at the next open
        regimes: dict[str, risk.Regime] = {}
        if strategy.market_filter_days:
            for m in open_m:
                b = benchmarks.get(m)
                bi = b.index.get(d) if b is not None else None
                if b is not None and bi is not None:
                    regimes[m] = risk.regime(b.close[: bi + 1], strategy.market_filter_days)
        for sid in sorted(st.positions):
            sec, pos = by_id[sid], st.positions[sid]
            if sid in st.pending or sec.ref.market not in open_m:
                continue
            si = sec.scores.index.get(d)
            reason = None
            if si is not None and risk.may_sell_on_score(strategy, pos.held):
                if sec.scores.ratings[si] in strategy.exit_ratings:
                    reason = "rating"
                elif (
                    strategy.exit_below_score is not None
                    and sec.scores.composite[si] < strategy.exit_below_score
                ):
                    reason = "score"
            if (
                reason is None
                and strategy.max_hold_sessions
                and pos.held >= strategy.max_hold_sessions
            ):
                reason = "max_hold"
            if reason:
                st.pending[sid] = _Pending("sell", d, reason)
                st.orders.append(Order(d, sid, "sell", reason))
        for m, rg in regimes.items():
            if not rg.turned:
                continue
            held: dict[int, float] = {}
            for sid in st.positions:
                sec = by_id[sid]
                if sec.ref.market != m or sid in st.pending:
                    continue
                si = sec.scores.index.get(d)
                held[sid] = float(sec.scores.composite[si]) if si is not None else -math.inf
            for sid in risk.trim(held, strategy.market_filter_sell_pct):
                st.pending[sid] = _Pending("sell", d, "market")
                st.orders.append(Order(d, sid, "sell", "market"))

        if k % strategy.rebalance_every == 0:
            selling = sum(1 for p in st.pending.values() if p.side == "sell")
            buying = sum(1 for p in st.pending.values() if p.side == "buy")
            slots = strategy.max_positions - (len(st.positions) - selling) - buying
            if slots > 0:
                cands = []
                for s in securities:
                    sid = s.ref.id
                    if s.ref.market not in open_m or sid in st.positions or sid in st.pending:
                        continue
                    if s.ref.market in regimes and regimes[s.ref.market].bad:
                        continue
                    si = s.scores.index.get(d)
                    if si is None or not s.member(d):
                        continue
                    if (
                        sid in st.last_exit
                        and k - st.last_exit[sid] <= strategy.reentry_cooldown_sessions
                    ):
                        continue
                    comp = float(s.scores.composite[si])
                    if (
                        s.scores.ratings[si] in strategy.entry_ratings
                        and int(s.scores.confidence[si]) >= strategy.min_confidence
                        and (strategy.min_entry_score is None or comp >= strategy.min_entry_score)
                    ):
                        cands.append((-comp, -int(s.scores.confidence[si]), sid))
                keep = [
                    sid
                    for sid in st.positions
                    if st.pending.get(sid) is None or st.pending[sid].side != "sell"
                ] + [sid for sid, p in st.pending.items() if p.side == "buy"]
                ranked = [sid for _, _, sid in sorted(cands)]
                for sid in risk.pick(ranked, slots, strategy, sector_of, keep):
                    st.pending[sid] = _Pending("buy", d, "entry")
                    st.orders.append(Order(d, sid, "buy", "entry"))
        prev_equity = equity

    # still open at the end: valued at the last close (no exit costs)
    last = all_days[-1] if all_days else end
    for sid in sorted(st.positions):
        pos = st.positions.pop(sid)
        sec = by_id[sid]
        t = pos.trade
        t.exit_date, t.exit_price, t.exit_reason, t.hold_sessions = (
            last,
            pos.last_close,
            "open",
            pos.held,
        )
        t.proceeds_base = t.shares * pos.last_close * rate(sec.ref.currency, last, sec.ref.market)
        st.trades.append(t)
    st.trades.sort(key=lambda t: (t.entry_date, t.symbol))
    return SimResult(
        curve,
        st.trades,
        st.orders,
        bench_market,
        base_currency,
        st.fx_missing,
        {k: round(v, 2) for k, v in st.costs.items()},
        st.unfilled,
    )
