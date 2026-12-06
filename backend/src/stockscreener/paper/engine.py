"""One trading session of a paper account (pure).

The same order as the Backtest Lab's simulation, one session at a time:

1. corporate actions: splits rescale holdings, dividends are paid on shares held at the
   previous close;
2. orders fill at the open, sells first, but only orders placed *before* that open (an order
   placed during the day fills at the next session's open);
3. stops and profit targets (auto accounts) are checked against the session's range;
4. holdings are valued at the close;
5. auto accounts decide exits and new buys from that session's stored scores; those orders
   fill at the next open.

Cash is held in the account's base currency. A stock in another currency is bought and sold
through a conversion at the Bank of Canada rate known at that moment, plus an optional fee.
Prices are the stored (split-adjusted, not dividend-adjusted) bars; dividends arrive as cash.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

from stockscreener.backtest import risk
from stockscreener.backtest.config import StrategyConfig


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    close: float
    dividend: float = 0.0
    split_ratio: float = 1.0


@dataclass
class Holding:
    security_id: int
    shares: float
    cost_base: float  # what the shares cost in the base currency, fees included
    entry_price: float  # average fill price per share, in the stock's currency
    opened_on: date
    peak: float  # highest close since entry (trailing stop)
    held_sessions: int = 0
    last_close: float | None = None


@dataclass(frozen=True)
class OrderIn:
    id: int
    security_id: int
    side: str  # buy | sell
    quantity: float | None  # shares; None = "one slot" (auto buys) or "everything" (sells)
    created_at: datetime


@dataclass(frozen=True)
class Fill:
    order_id: int | None  # None = a stop or target triggered during the session
    security_id: int
    side: str
    price: float  # per share, stock currency, slippage included
    shares: float
    cash_change: float  # base currency (+ for sells)
    commission: float
    fx_rate: float  # base currency per unit of the stock's currency
    realized: float | None  # sells: proceeds - cost, base currency
    reason: str


@dataclass(frozen=True)
class Rejection:
    order_id: int
    reason: str


@dataclass(frozen=True)
class Costs:
    commission: float = 0.0  # per trade, base currency
    slippage_bps: float = 10.0  # each side
    fx_fee_pct: float = 0.0  # conversion, each side
    fractional: bool = False  # whole shares only unless True


@dataclass
class AccountState:
    cash: float
    holdings: dict[int, Holding] = field(default_factory=dict)
    sessions_done: int = 0  # sessions processed so far (cooldowns, rebalancing)
    last_exit: dict[int, int] = field(default_factory=dict)  # security -> sessions_done


@dataclass(frozen=True)
class Session:
    """What is known about one trading day. `rate(ccy, at)` = base units per unit of `ccy`
    known at `at` (None if no rate yet)."""

    day: date
    base: str  # the account's currency
    bars: dict[int, Bar]
    currency: dict[int, str]
    opens_at: dict[int, datetime]  # per security: its market's open that day
    closes_at: dict[int, datetime]  # ... and its close
    rate: Callable[[str, datetime], float | None]
    market: dict[int, str] = field(default_factory=dict)  # per security: US | TSX


@dataclass
class SessionResult:
    fills: list[Fill] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    still_pending: list[OrderIn] = field(default_factory=list)
    dividends: dict[int, float] = field(default_factory=dict)  # base currency, after tax
    withheld: dict[int, float] = field(default_factory=dict)  # tax kept back, base currency
    splits: dict[int, float] = field(default_factory=dict)
    equity: float = 0.0
    invested: float = 0.0
    stale_prices: list[int] = field(default_factory=list)  # held, no close today


def _shares(amount: float, price: float, fractional: bool) -> float:
    raw = amount / price
    return round(raw, 6) if fractional else float(math.floor(raw + 1e-9))


def equity_now(state: AccountState, valued: dict[int, float]) -> float:
    return state.cash + sum(valued.values())


def run_session(
    state: AccountState,
    pending: list[OrderIn],
    s: Session,
    costs: Costs,
    strategy: StrategyConfig | None,
    prev_equity: float,
) -> SessionResult:
    """Steps 1-4 for one session (decisions are `decide`). Mutates `state`."""
    res = SessionResult()
    slip = costs.slippage_bps / 10_000
    fee = costs.fx_fee_pct / 100

    def fx(sid: int, at: datetime) -> float | None:
        return s.rate(s.currency[sid], at)

    def conv_fee(sid: int) -> float:
        return fee if s.currency[sid] != s.base else 0.0

    # 1. corporate actions, on shares held at the previous close
    for sid, h in state.holdings.items():
        bar = s.bars.get(sid)
        if bar is None:
            continue
        if bar.split_ratio and bar.split_ratio != 1.0:
            h.shares *= bar.split_ratio
            h.entry_price /= bar.split_ratio
            h.peak /= bar.split_ratio
            if h.last_close is not None:
                h.last_close /= bar.split_ratio
            res.splits[sid] = bar.split_ratio
        if bar.dividend > 0:
            r = fx(sid, s.opens_at[sid])
            if r is not None:
                amount = h.shares * bar.dividend * r * (1 - conv_fee(sid))
                tax = (
                    risk.withheld(strategy, s.market.get(sid, ""), amount)
                    if strategy is not None
                    else 0.0
                )
                state.cash += amount - tax
                res.dividends[sid] = amount - tax
                if tax:
                    res.withheld[sid] = tax

    def sell(
        sid: int, shares: float, price: float, at: datetime, order_id: int | None, reason: str
    ) -> None:
        h = state.holdings[sid]
        r = fx(sid, at) or 1.0
        proceeds = shares * price * r * (1 - conv_fee(sid)) - costs.commission
        part = shares / h.shares if h.shares else 1.0
        cost = h.cost_base * part
        state.cash += proceeds
        h.shares -= shares
        h.cost_base -= cost
        if h.shares <= 1e-9:
            del state.holdings[sid]
            state.last_exit[sid] = state.sessions_done
        res.fills.append(
            Fill(
                order_id,
                sid,
                "sell",
                price,
                shares,
                proceeds,
                costs.commission,
                r,
                proceeds - cost,
                reason,
            )
        )

    # 2. fills at the open: sells, then buys
    ordered = sorted(pending, key=lambda o: (o.side != "sell", o.created_at, o.id))
    for o in ordered:
        bar = s.bars.get(o.security_id)
        opens = s.opens_at.get(o.security_id)
        if bar is None or opens is None or o.created_at >= opens:
            res.still_pending.append(o)  # not open yet, or no trading today
            continue
        if o.side == "sell":
            held = state.holdings.get(o.security_id)
            if held is None:
                res.rejections.append(Rejection(o.id, "no shares to sell"))
                continue
            qty = held.shares if o.quantity is None else o.quantity
            if qty > held.shares + 1e-9:
                res.rejections.append(Rejection(o.id, f"only {held.shares:g} shares held"))
                continue
            sell(o.security_id, min(qty, held.shares), bar.open * (1 - slip), opens, o.id, "order")
            continue
        r = fx(o.security_id, opens)
        if r is None:
            res.rejections.append(Rejection(o.id, "no exchange rate yet"))
            continue
        price = bar.open * (1 + slip)
        conv = 1 + conv_fee(o.security_id)
        if o.quantity is None:  # one slot of the auto strategy
            if strategy is not None:
                budget = risk.budget(strategy, prev_equity, state.cash) - costs.commission
            else:
                budget = min(prev_equity, state.cash) - costs.commission
            qty = _shares(budget / conv / r, price, costs.fractional) if budget > 0 else 0.0
        else:
            qty = o.quantity
        if qty <= 0:
            res.rejections.append(Rejection(o.id, "not enough cash for one share"))
            continue
        total = qty * price * r * conv + costs.commission
        if total > state.cash + 1e-6:
            res.rejections.append(
                Rejection(o.id, f"not enough cash (needs {total:,.2f}, has {state.cash:,.2f})")
            )
            continue
        state.cash -= total
        existing = state.holdings.get(o.security_id)
        if existing is None:
            state.holdings[o.security_id] = Holding(
                o.security_id, qty, total, price, s.day, peak=price, last_close=price
            )
        else:
            existing.entry_price = (existing.entry_price * existing.shares + price * qty) / (
                existing.shares + qty
            )
            existing.shares += qty
            existing.cost_base += total
        res.fills.append(
            Fill(o.id, o.security_id, "buy", price, qty, -total, costs.commission, r, None, "order")
        )

    # 3. stops and targets (auto accounts)
    if strategy is not None:
        for sid in sorted(state.holdings):
            h, bar = state.holdings[sid], s.bars.get(sid)
            if bar is None:
                continue
            stop, why = None, ""
            if strategy.stop_loss_pct:
                stop, why = h.entry_price * (1 - strategy.stop_loss_pct / 100), "stop_loss"
            if strategy.trailing_stop_pct:
                trail = h.peak * (1 - strategy.trailing_stop_pct / 100)
                if stop is None or trail > stop:
                    stop, why = trail, "trailing_stop"
            if stop is not None and bar.low <= stop:
                sell(sid, h.shares, min(bar.open, stop) * (1 - slip), s.opens_at[sid], None, why)
                continue
            if strategy.take_profit_pct:
                target = h.entry_price * (1 + strategy.take_profit_pct / 100)
                if bar.high >= target:
                    sell(
                        sid,
                        h.shares,
                        max(bar.open, target) * (1 - slip),
                        s.opens_at[sid],
                        None,
                        "take_profit",
                    )

    # 4. value at the close
    for sid, h in state.holdings.items():
        bar = s.bars.get(sid)
        if bar is None:
            res.stale_prices.append(sid)
        else:
            h.last_close = bar.close
            h.peak = max(h.peak, bar.close)
            h.held_sessions += 1
        price = h.last_close if h.last_close is not None else h.entry_price
        at = s.closes_at.get(sid)
        r = (fx(sid, at) if at is not None else None) or 1.0
        res.invested += h.shares * price * r
    res.equity = state.cash + res.invested
    state.sessions_done += 1
    return res


@dataclass(frozen=True)
class ScoreToday:
    security_id: int
    composite: float
    rating: str
    confidence: int


@dataclass(frozen=True)
class Decision:
    security_id: int
    side: str
    reason: str  # rating | score | max_hold | market | entry


def decide(
    state: AccountState,
    scores: dict[int, ScoreToday],
    strategy: StrategyConfig,
    pending: list[OrderIn],
    universe: set[int],
    market: dict[int, str] | None = None,
    regimes: dict[str, risk.Regime] | None = None,
    sector: dict[int, str | None] | None = None,
) -> list[Decision]:
    """Exits and new buys at the close from that session's scores (filled next open).
    `regimes` = each market's bad-market state at this close (the risk rule is off for a
    market without one); `market` and `sector` per security."""
    out: list[Decision] = []
    market, regimes, sector = market or {}, regimes or {}, sector or {}
    waiting = {o.security_id: o.side for o in pending}
    for sid in sorted(state.holdings):
        if sid in waiting:
            continue
        h, sc = state.holdings[sid], scores.get(sid)
        reason = None
        if sc is not None and risk.may_sell_on_score(strategy, h.held_sessions):
            if sc.rating in strategy.exit_ratings:
                reason = "rating"
            elif strategy.exit_below_score is not None and sc.composite < strategy.exit_below_score:
                reason = "score"
        if (
            reason is None
            and strategy.max_hold_sessions
            and h.held_sessions >= (strategy.max_hold_sessions)
        ):
            reason = "max_hold"
        if reason:
            out.append(Decision(sid, "sell", reason))
    selling_now = {d.security_id for d in out}
    for m, rg in sorted(regimes.items()):
        if not rg.turned:
            continue
        held: dict[int, float] = {}
        for sid in state.holdings:
            if market.get(sid) != m or sid in waiting or sid in selling_now:
                continue
            sc = scores.get(sid)
            held[sid] = sc.composite if sc is not None else -math.inf
        for sid in risk.trim(held, strategy.market_filter_sell_pct):
            out.append(Decision(sid, "sell", "market"))
            selling_now.add(sid)
    # sessions_done was already advanced for today, so today is sessions_done - 1
    k = state.sessions_done - 1
    if k % strategy.rebalance_every != 0:
        return out
    selling = sum(1 for d in out if d.side == "sell") + sum(
        1 for v in waiting.values() if v == "sell"
    )
    buying = sum(1 for v in waiting.values() if v == "buy")
    slots = strategy.max_positions - (len(state.holdings) - selling) - buying
    if slots <= 0:
        return out
    cands = []
    for sid, sc in scores.items():
        if sid not in universe or sid in state.holdings or sid in waiting:
            continue
        here = regimes.get(market.get(sid, ""))
        if here is not None and here.bad:
            continue
        last = state.last_exit.get(sid)
        if last is not None and k - last <= strategy.reentry_cooldown_sessions:
            continue
        if (
            sc.rating in strategy.entry_ratings
            and sc.confidence >= strategy.min_confidence
            and (strategy.min_entry_score is None or sc.composite >= strategy.min_entry_score)
        ):
            cands.append((-sc.composite, -sc.confidence, sid))
    keep = [sid for sid in state.holdings if sid not in selling_now and waiting.get(sid) != "sell"]
    keep += [sid for sid, v in waiting.items() if v == "buy"]
    ranked = [sid for _, _, sid in sorted(cands)]
    out += [
        Decision(sid, "buy", "entry") for sid in risk.pick(ranked, slots, strategy, sector, keep)
    ]
    return out
