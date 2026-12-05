"""Paper trading: accounts, orders, the nightly session runner, portfolio view and journal.

Sessions are processed in order once a day's bars are stored (`run_paper`, queued after
the nightly scoring). Each session runs `engine.run_session`; auto accounts then decide with
that session's stored scores (available at its close), and those orders fill at the next
open. Everything is simulated: nothing here talks to a broker (rule 8).
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.config import StrategyConfig, default_strategy
from stockscreener.backtest.history import price_series
from stockscreener.backtest.risk import Regime, regime
from stockscreener.backtest.simulate import FxTable
from stockscreener.db.models import (
    JournalEntry,
    ModelProfile,
    ModelVersion,
    PaperAccount,
    PaperEquity,
    PaperOrder,
    PaperPosition,
    PriceBar,
    Score,
    Security,
    UniverseList,
    UniverseMember,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import (
    MARKETS,
    Market,
    display_symbol,
    parse_symbol,
    session_close_utc,
    session_open_utc,
    sessions,
)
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
from stockscreener.prices import load_bars
from stockscreener.scoring.data import load_fx_obs

log = logging.getLogger(__name__)

UNIVERSES = ("sp500", "tsx60", "tsxcomp", "watchlist")
CURRENCIES = ("CAD", "USD")
HOME_MARKET = {"USD": Market.US, "CAD": Market.TSX}
# A market's bars are waited for this long after its close; after that the day is processed
# without them (holdings keep their last price, orders wait for the next session).
DATA_WAIT = timedelta(days=4)
SETTLE = timedelta(minutes=30)
DEFAULT_SELL_RATINGS = ("Sell", "Strong Sell")


class PaperError(ValueError):
    pass


class AccountSettings(BaseModel):
    """What the user chooses when creating or editing an account."""

    name: str = Field(min_length=1, max_length=100)
    base_currency: str = "CAD"
    starting_cash: float = Field(default=100_000.0, gt=0, le=1e9)
    mode: str = "manual"
    profile_id: int | None = None
    strategy: StrategyConfig | None = None
    universe: str | None = None
    watchlist_id: int | None = None
    commission: float = Field(default=0.0, ge=0, le=100)
    slippage_bps: float = Field(default=10.0, ge=0, le=500)
    fx_fee_pct: float = Field(default=0.0, ge=0, le=5)
    fractional: bool = False

    @field_validator("base_currency")
    @classmethod
    def _ccy(cls, v: str) -> str:
        v = v.upper()
        if v not in CURRENCIES:
            raise ValueError("base currency must be CAD or USD")
        return v

    @field_validator("mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in ("manual", "auto"):
            raise ValueError("mode must be manual or auto")
        return v

    @field_validator("universe")
    @classmethod
    def _universe(cls, v: str | None) -> str | None:
        if v is not None and v not in UNIVERSES:
            raise ValueError(f"universe must be one of {', '.join(UNIVERSES)}")
        return v


# ---------------------------------------------------------------- accounts


async def _check_links(db: AsyncSession, user_id: int, s: AccountSettings) -> None:
    if s.profile_id is not None:
        p = await db.get(ModelProfile, s.profile_id)
        if p is None or p.user_id != user_id:
            raise PaperError("Model not found.")
    if s.watchlist_id is not None:
        w = await db.get(Watchlist, s.watchlist_id)
        if w is None or w.user_id != user_id:
            raise PaperError("Watchlist not found.")
    if s.mode == "auto":
        if s.universe is None:
            raise PaperError("Pick which stocks the model may buy (a list or a watchlist).")
        if s.universe == "watchlist" and s.watchlist_id is None:
            raise PaperError("Pick the watchlist the model may buy from.")


async def create_account(
    db: AsyncSession, user_id: int, s: AccountSettings, now: datetime | None = None
) -> PaperAccount:
    now = now or datetime.now(UTC)
    await _check_links(db, user_id, s)
    if await db.scalar(
        select(PaperAccount.id).where(PaperAccount.user_id == user_id, PaperAccount.name == s.name)
    ):
        raise PaperError(f"You already have an account called {s.name!r}.")
    strategy = s.strategy
    if s.mode == "auto" and strategy is None:
        strategy = default_strategy("swing")
    acct = PaperAccount(
        user_id=user_id,
        name=s.name,
        base_currency=s.base_currency,
        starting_cash=s.starting_cash,
        cash=s.starting_cash,
        mode=s.mode,
        profile_id=s.profile_id,
        strategy=strategy.model_dump() if strategy else None,
        universe=s.universe,
        watchlist_id=s.watchlist_id,
        commission=s.commission,
        slippage_bps=s.slippage_bps,
        fx_fee_pct=s.fx_fee_pct,
        fractional=s.fractional,
        paused=False,
        sessions_done=0,
        last_exit={},
        started_on=now.astimezone(MARKETS[HOME_MARKET[s.base_currency]].timezone).date(),
    )
    db.add(acct)
    await db.commit()
    await db.refresh(acct)
    return acct


async def list_accounts(db: AsyncSession, user_id: int) -> list[PaperAccount]:
    rows = await db.scalars(
        select(PaperAccount).where(PaperAccount.user_id == user_id).order_by(PaperAccount.id)
    )
    return list(rows.all())


async def get_account(db: AsyncSession, user_id: int, account_id: int) -> PaperAccount:
    acct = await db.get(PaperAccount, account_id)
    if acct is None or acct.user_id != user_id:
        raise PaperError("Paper account not found.")
    return acct


async def update_account(
    db: AsyncSession,
    user_id: int,
    account_id: int,
    *,
    name: str | None = None,
    paused: bool | None = None,
    profile_id: int | None = None,
    strategy: StrategyConfig | None = None,
    universe: str | None = None,
    watchlist_id: int | None = None,
    mode: str | None = None,
) -> PaperAccount:
    """Change the rules going forward. Cash, positions and history stay as they are."""
    acct = await get_account(db, user_id, account_id)
    s = AccountSettings(
        name=name or acct.name,
        base_currency=acct.base_currency,
        starting_cash=acct.starting_cash,
        mode=mode or acct.mode,
        profile_id=profile_id if profile_id is not None else acct.profile_id,
        strategy=strategy
        or (StrategyConfig.model_validate(acct.strategy) if acct.strategy else None),
        universe=universe or acct.universe,
        watchlist_id=watchlist_id if watchlist_id is not None else acct.watchlist_id,
    )
    await _check_links(db, user_id, s)
    if s.name != acct.name and await db.scalar(
        select(PaperAccount.id).where(PaperAccount.user_id == user_id, PaperAccount.name == s.name)
    ):
        raise PaperError(f"You already have an account called {s.name!r}.")
    acct.name = s.name
    acct.mode = s.mode
    acct.profile_id = s.profile_id
    if s.mode == "auto" and s.strategy is None:
        s.strategy = default_strategy("swing")
    acct.strategy = s.strategy.model_dump() if s.strategy else None
    acct.universe = s.universe
    acct.watchlist_id = s.watchlist_id
    if paused is not None:
        acct.paused = paused
    await db.commit()
    return acct


async def delete_account(db: AsyncSession, user_id: int, account_id: int) -> None:
    acct = await get_account(db, user_id, account_id)
    await db.delete(acct)
    await db.commit()


# ---------------------------------------------------------------- orders


async def place_order(
    db: AsyncSession,
    user_id: int,
    account_id: int,
    symbol: str,
    side: str,
    quantity: float | None,
    note: str | None = None,
    now: datetime | None = None,
) -> PaperOrder:
    """A market order for the next session's open (after `now`)."""
    now = now or datetime.now(UTC)
    acct = await get_account(db, user_id, account_id)
    if side not in ("buy", "sell"):
        raise PaperError("Side must be buy or sell.")
    if quantity is not None and quantity <= 0:
        raise PaperError("Quantity must be more than zero.")
    if side == "buy" and quantity is None:
        raise PaperError("Say how many shares to buy.")
    if quantity is not None and not acct.fractional and quantity != int(quantity):
        raise PaperError("This account trades whole shares only.")
    try:
        sym, market = parse_symbol(symbol)
    except ValueError as exc:
        raise PaperError(str(exc)) from exc
    sec = await db.scalar(
        select(Security).where(Security.symbol == sym, Security.market == market.value)
    )
    if sec is None:
        raise PaperError(f"{symbol} isn't tracked yet: add it to a watchlist first.")
    if side == "sell":
        held = await db.get(PaperPosition, (acct.id, sec.id))
        if held is None:
            raise PaperError(f"This account doesn't hold {display_symbol(sec.symbol, sec.market)}.")
        if quantity is not None and quantity > held.shares + 1e-9:
            raise PaperError(f"Only {held.shares:g} shares held.")
    order = PaperOrder(
        account_id=acct.id,
        security_id=sec.id,
        side=side,
        quantity=quantity,
        status="pending",
        source="manual",
        note=note or None,
        created_at=now,
    )
    db.add(order)
    await db.flush()
    if note:
        db.add(
            JournalEntry(
                user_id=user_id,
                account_id=acct.id,
                security_id=sec.id,
                order_id=order.id,
                kind="trade",
                title=f"{side.title()} {display_symbol(sec.symbol, sec.market)}",
                body=note,
                created_at=now,
                updated_at=now,
            )
        )
    await db.commit()
    return order


async def cancel_order(db: AsyncSession, user_id: int, order_id: int) -> PaperOrder:
    order = await db.get(PaperOrder, order_id)
    if order is None:
        raise PaperError("Order not found.")
    await get_account(db, user_id, order.account_id)
    if order.status != "pending":
        raise PaperError("Only orders that haven't filled yet can be cancelled.")
    order.status = "cancelled"
    order.message = "cancelled"
    await db.commit()
    return order


# ---------------------------------------------------------------- the session runner


@dataclass
class RunReport:
    sessions: int = 0
    fills: int = 0
    rejected: int = 0
    decisions: int = 0
    waiting_for: str | None = None
    errors: list[str] = field(default_factory=list)


async def _latest_version(db: AsyncSession, profile_id: int) -> ModelVersion | None:
    return await db.scalar(
        select(ModelVersion)
        .where(ModelVersion.profile_id == profile_id)
        .order_by(ModelVersion.version.desc())
        .limit(1)
    )


async def _profile_for(db: AsyncSession, acct: PaperAccount) -> int | None:
    if acct.profile_id is not None:
        return acct.profile_id
    return await db.scalar(
        select(ModelProfile.id)
        .where(ModelProfile.user_id == acct.user_id, ModelProfile.archived.is_(False))
        .order_by(ModelProfile.is_default.desc(), ModelProfile.id)
        .limit(1)
    )


async def universe_ids(db: AsyncSession, acct: PaperAccount) -> set[int]:
    """The stocks an auto account may buy: today's members of a list, or a watchlist."""
    if acct.universe == "watchlist":
        if acct.watchlist_id is None:
            return set()
        rows = await db.scalars(
            select(WatchlistItem.security_id)
            .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
            .where(Watchlist.id == acct.watchlist_id, Watchlist.user_id == acct.user_id)
        )
        return set(rows.all())
    if acct.universe is None:
        return set()
    rows = await db.scalars(
        select(UniverseMember.security_id)
        .join(UniverseList, UniverseList.id == UniverseMember.list_id)
        .where(UniverseList.slug == acct.universe, UniverseMember.valid_to.is_(None))
    )
    return set(rows.all())


def _bar(b: PriceBar) -> Bar:
    return Bar(
        float(b.open),
        float(b.high),
        float(b.low),
        float(b.close),
        float(b.dividend or 0.0),
        float(b.split_ratio or 1.0),
    )


async def process_account(
    db: AsyncSession, acct: PaperAccount, now: datetime | None = None
) -> RunReport:
    """Run every finished session since the account was last brought up to date."""
    now = now or datetime.now(UTC)
    rep = RunReport()
    first = (
        acct.processed_through + timedelta(days=1) if acct.processed_through else acct.started_on
    )
    if first > now.date():
        return rep
    strategy = StrategyConfig.model_validate(acct.strategy) if acct.mode == "auto" else None
    version: ModelVersion | None = None
    universe: set[int] = set()
    if strategy is not None:
        pid = await _profile_for(db, acct)
        version = await _latest_version(db, pid) if pid is not None else None
        universe = await universe_ids(db, acct)

    positions = list(
        (await db.scalars(select(PaperPosition).where(PaperPosition.account_id == acct.id))).all()
    )
    pending_rows = {
        o.id: o
        for o in (
            await db.scalars(
                select(PaperOrder).where(
                    PaperOrder.account_id == acct.id, PaperOrder.status == "pending"
                )
            )
        ).all()
    }
    ids = {p.security_id for p in positions} | {o.security_id for o in pending_rows.values()}
    ids |= universe
    secs = {
        s.id: s
        for s in (await db.scalars(select(Security).where(Security.id.in_(ids or {-1})))).all()
    }
    markets = {Market(s.market) for s in secs.values()} or {HOME_MARKET[acct.base_currency]}
    days = sorted({d for m in markets for d in sessions(m, first, now.date())})
    if not days:
        return rep

    # Which markets have stored bars for which days (any stock of that market)
    have = {
        (m, d)
        for m, d in (
            await db.execute(
                select(Security.market, PriceBar.date)
                .join(Security, Security.id == PriceBar.security_id)
                .where(PriceBar.date >= days[0], PriceBar.date <= days[-1])
                .distinct()
            )
        ).all()
    }
    bars: dict[date, dict[int, Bar]] = {}
    for b in (
        await db.scalars(
            select(PriceBar).where(
                PriceBar.security_id.in_(list(secs) or [-1]),
                PriceBar.date >= days[0],
                PriceBar.date <= days[-1],
            )
        )
    ).all():
        bars.setdefault(b.date, {})[b.security_id] = _bar(b)
    fx = FxTable(await load_fx_obs(db, days[0] - timedelta(days=14), now))

    def rate(ccy: str, at: datetime) -> float | None:
        return fx.rate(ccy, acct.base_currency, at)

    score_days: set[date] = set()
    if version is not None:
        score_days = set(
            (
                await db.scalars(
                    select(Score.date)
                    .where(Score.model_version_id == version.id, Score.date >= days[0])
                    .distinct()
                )
            ).all()
        )

    state = AccountState(
        cash=acct.cash,
        holdings={
            p.security_id: Holding(
                p.security_id,
                p.shares,
                p.cost_base,
                p.entry_price,
                p.opened_on,
                p.peak,
                p.held_sessions,
                p.last_close,
            )
            for p in positions
        },
        sessions_done=acct.sessions_done,
        last_exit={int(k): v for k, v in (acct.last_exit or {}).items()},
    )
    costs = Costs(acct.commission, acct.slippage_bps, acct.fx_fee_pct, acct.fractional)
    prev_equity = await db.scalar(
        select(PaperEquity.equity)
        .where(PaperEquity.account_id == acct.id)
        .order_by(PaperEquity.date.desc())
        .limit(1)
    )
    prev = float(prev_equity) if prev_equity is not None else acct.cash
    processed: date | None = None

    for d in days:
        trading = [m for m in markets if d in sessions(m, d, d)]
        closes = {m: session_close_utc(m, d) for m in trading}
        last_close = max(closes.values())
        if last_close + SETTLE > now:
            break
        missing = [m for m in trading if (m.value, d) not in have]
        if missing and last_close + DATA_WAIT > now:
            rep.waiting_for = f"prices for {d} ({', '.join(sorted(m.value for m in missing))})"
            break
        decide_today = strategy is not None and version is not None
        if decide_today and d not in score_days:
            if not any(x > d for x in score_days) and last_close + DATA_WAIT > now:
                rep.waiting_for = f"scores for {d}"
                break
            decide_today = False  # a day the scores were never computed: no new decisions

        sess = Session(
            day=d,
            base=acct.base_currency,
            bars=bars.get(d, {}),
            currency={sid: s.currency for sid, s in secs.items()},
            opens_at={
                sid: session_open_utc(s.market, d)
                for sid, s in secs.items()
                if Market(s.market) in closes
            },
            closes_at={sid: last_close for sid in secs},
            rate=rate,
            market={sid: s.market for sid, s in secs.items()},
        )
        pending = [
            OrderIn(o.id, o.security_id, o.side, o.quantity, o.created_at)
            for o in sorted(pending_rows.values(), key=lambda o: o.id)
        ]
        res = run_session(state, pending, sess, costs, strategy, prev)
        rep.sessions += 1

        for f in res.fills:
            opened = sess.opens_at.get(f.security_id, last_close)
            row = pending_rows.pop(f.order_id, None) if f.order_id is not None else None
            if row is None:  # a stop or a profit target
                row = PaperOrder(
                    account_id=acct.id,
                    security_id=f.security_id,
                    side=f.side,
                    quantity=f.shares,
                    source="auto",
                    reason=f.reason,
                    created_at=opened,
                )
                db.add(row)
                sec = secs[f.security_id]
                db.add(
                    JournalEntry(
                        user_id=acct.user_id,
                        account_id=acct.id,
                        security_id=f.security_id,
                        kind="auto",
                        title=f"Sold {display_symbol(sec.symbol, sec.market)}: "
                        f"{f.reason.replace('_', ' ')}",
                        body=f"{f.shares:g} shares at {f.price:,.2f} {sec.currency} "
                        f"on {d}. Realized {f.realized or 0:+,.2f} {acct.base_currency}.",
                        created_at=opened,
                        updated_at=opened,
                    )
                )
            row.status = "filled"
            row.filled_at = opened
            row.fill_price = f.price
            row.fill_shares = f.shares
            row.cash_change = f.cash_change
            row.commission = f.commission
            row.fx_rate = f.fx_rate
            row.realized = f.realized
            rep.fills += 1
        for r in res.rejections:
            row = pending_rows.pop(r.order_id, None)
            if row is not None:
                row.status = "rejected"
                row.message = r.reason[:300]
                rep.rejected += 1
        for sid, amount in res.dividends.items():
            db.add(
                PaperOrder(
                    account_id=acct.id,
                    security_id=sid,
                    side="dividend",
                    status="filled",
                    source="auto",
                    reason="dividend",
                    created_at=sess.opens_at.get(sid, last_close),
                    filled_at=sess.opens_at.get(sid, last_close),
                    cash_change=amount,
                    fill_price=sess.bars[sid].dividend,
                    message=(
                        f"{res.withheld[sid]:,.2f} withheld as US tax"
                        if sid in res.withheld
                        else None
                    ),
                )
            )
        await db.execute(
            insert(PaperEquity)
            .values(
                account_id=acct.id,
                date=d,
                equity=res.equity,
                cash=state.cash,
                invested=res.invested,
            )
            .on_conflict_do_update(
                index_elements=["account_id", "date"],
                set_={"equity": res.equity, "cash": state.cash, "invested": res.invested},
            )
        )

        if decide_today and strategy is not None and version is not None:
            new = await _decide(
                db,
                acct,
                state,
                strategy,
                version,
                d,
                last_close,
                universe,
                list(pending_rows.values()),
                secs,
            )
            for o in new:
                pending_rows[o.id] = o
            rep.decisions += len(new)
        prev = res.equity
        processed = d

    await db.execute(delete(PaperPosition).where(PaperPosition.account_id == acct.id))
    for h in state.holdings.values():
        db.add(
            PaperPosition(
                account_id=acct.id,
                security_id=h.security_id,
                shares=h.shares,
                cost_base=h.cost_base,
                entry_price=h.entry_price,
                opened_on=h.opened_on,
                peak=h.peak,
                held_sessions=h.held_sessions,
                last_close=h.last_close,
            )
        )
    acct.cash = state.cash
    acct.sessions_done = state.sessions_done
    acct.last_exit = {str(k): v for k, v in state.last_exit.items()}
    if processed is not None:
        acct.processed_through = processed
    acct.last_error = None
    await db.commit()
    return rep


async def _decide(
    db: AsyncSession,
    acct: PaperAccount,
    state: AccountState,
    strategy: StrategyConfig,
    version: ModelVersion,
    day: date,
    decided_at: datetime,
    universe: set[int],
    pending: Sequence[PaperOrder],
    secs: dict[int, Security],
) -> list[PaperOrder]:
    """The model's orders at `day`'s close, from that session's scores only."""
    rows = (
        await db.scalars(
            select(Score).where(
                Score.model_version_id == version.id,
                Score.date == day,
                Score.available_at <= decided_at,
            )
        )
    ).all()
    today = {
        r.security_id: ScoreToday(r.security_id, float(r.composite), r.rating, int(r.confidence))
        for r in rows
    }
    summaries = {r.security_id: r.summary for r in rows}
    waiting = [OrderIn(o.id, o.security_id, o.side, o.quantity, o.created_at) for o in pending]
    ids = set(universe) | set(state.holdings)
    info = (
        await db.execute(
            select(Security.id, Security.market, Security.sector).where(Security.id.in_(ids))
        )
    ).all()
    market = {i: m for i, m, _ in info}
    sector = {i: s for i, _, s in info}
    regimes = await market_regimes(db, strategy, {*market.values()}, day)
    out: list[PaperOrder] = []
    for dec in decide(state, today, strategy, waiting, universe, market, regimes, sector):
        if dec.security_id not in secs:
            sec = await db.get(Security, dec.security_id)
            if sec is None:
                continue
            secs[dec.security_id] = sec
        o = PaperOrder(
            account_id=acct.id,
            security_id=dec.security_id,
            side=dec.side,
            quantity=None,
            status="pending",
            source="auto",
            reason=dec.reason,
            created_at=decided_at,
        )
        db.add(o)
        await db.flush()
        out.append(o)
        sec = secs[dec.security_id]
        sc = today.get(dec.security_id)
        db.add(
            JournalEntry(
                user_id=acct.user_id,
                account_id=acct.id,
                security_id=dec.security_id,
                order_id=o.id,
                kind="auto",
                title=f"Model {'buys' if dec.side == 'buy' else 'sells'} "
                f"{display_symbol(sec.symbol, sec.market)}: {REASONS.get(dec.reason, dec.reason)}",
                body=_why(sc, summaries.get(dec.security_id), day),
                created_at=decided_at,
                updated_at=decided_at,
            )
        )
    return out


async def market_regimes(
    db: AsyncSession, strategy: StrategyConfig, markets: set[str], day: date
) -> dict[str, Regime]:
    """Each market's bad-market state at `day`'s close, from its index's closes up to that
    day (same as the Backtest Lab). None for a market whose index didn't trade that day."""
    days = strategy.market_filter_days
    if not days:
        return {}
    out: dict[str, Regime] = {}
    for m in sorted(markets):
        sym, mk = parse_symbol(MARKETS[Market(m)].benchmark_symbol)
        sid = await db.scalar(
            select(Security.id).where(Security.symbol == sym, Security.market == mk.value)
        )
        if sid is None:
            continue
        ps = price_series(await load_bars(db, sid, day - timedelta(days=days * 2 + 30), day))
        if ps.dates and ps.dates[-1] == day:
            out[m] = regime(ps.close, days)
    return out


REASONS = {
    "market": "the market turned bad (index below its long-term average)",
    "entry": "rating meets the buy rules",
    "rating": "rating fell to a sell rule",
    "score": "score fell below the exit level",
    "max_hold": "held for the longest allowed",
    "stop_loss": "stop-loss hit",
    "trailing_stop": "trailing stop hit",
    "take_profit": "profit target hit",
}


def _why(sc: ScoreToday | None, summary: dict[str, Any] | None, day: date) -> str:
    if sc is None:
        return f"Decided at the close on {day}; fills at the next open."
    lines = [
        f"Score {sc.composite:.0f} ({sc.rating}, confidence {sc.confidence}) at the close on "
        f"{day}; fills at the next open."
    ]
    top = (summary or {}).get("top") or []
    if isinstance(top, list) and top:
        lines.append("\nBiggest drivers:\n")
        for t in top[:5]:
            if isinstance(t, dict):
                lines.append(
                    f"- {t.get('label') or t.get('signal_type')}: "
                    f"{float(t.get('points') or 0):+.1f} pts"
                )
    return "\n".join(lines)


async def run_paper(db: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
    """Bring every active paper account up to date (job `paper_trading`)."""
    now = now or datetime.now(UTC)
    out: dict[str, Any] = {"accounts": 0, "sessions": 0, "fills": 0, "decisions": 0}
    errors: dict[int, str] = {}
    ids = list(
        (
            await db.scalars(
                select(PaperAccount.id)
                .where(PaperAccount.paused.is_(False))
                .order_by(PaperAccount.id)
            )
        ).all()
    )
    for aid in ids:
        acct = await db.get(PaperAccount, aid)
        if acct is None:
            continue
        try:
            rep = await process_account(db, acct, now)
        except Exception as exc:  # one account must not stop the others
            log.exception("paper account %s failed", aid)
            await db.rollback()
            errors[aid] = str(exc)[:300]
            acct = await db.get(PaperAccount, aid)
            if acct is not None:
                acct.last_error = str(exc)[:300]
                await db.commit()
            continue
        out["accounts"] += 1
        out["sessions"] += rep.sessions
        out["fills"] += rep.fills
        out["decisions"] += rep.decisions
    out["errors"] = errors
    return out


# ---------------------------------------------------------------- portfolio view


async def latest_prices(db: AsyncSession, ids: Sequence[int]) -> dict[int, tuple[date, float]]:
    if not ids:
        return {}
    last = (
        select(PriceBar.security_id, func.max(PriceBar.date).label("d"))
        .where(PriceBar.security_id.in_(ids))
        .group_by(PriceBar.security_id)
        .subquery()
    )
    rows = await db.execute(
        select(PriceBar.security_id, PriceBar.date, PriceBar.close).join(
            last, (PriceBar.security_id == last.c.security_id) & (PriceBar.date == last.c.d)
        )
    )
    return {sid: (d, float(c)) for sid, d, c in rows.all()}


async def latest_scores(
    db: AsyncSession, version_id: int, ids: Sequence[int], now: datetime
) -> dict[int, Score]:
    if not ids:
        return {}
    last = (
        select(Score.security_id, func.max(Score.date).label("d"))
        .where(
            Score.model_version_id == version_id,
            Score.security_id.in_(ids),
            Score.available_at <= now,
        )
        .group_by(Score.security_id)
        .subquery()
    )
    rows = await db.scalars(
        select(Score)
        .join(last, (Score.security_id == last.c.security_id) & (Score.date == last.c.d))
        .where(Score.model_version_id == version_id)
    )
    return {r.security_id: r for r in rows.all()}


def sell_ratings(acct: PaperAccount) -> tuple[str, ...]:
    if acct.strategy:
        exits = StrategyConfig.model_validate(acct.strategy).exit_ratings
        if exits:
            return tuple(exits)
    return DEFAULT_SELL_RATINGS


async def account_view(
    db: AsyncSession, user_id: int, account_id: int, now: datetime | None = None
) -> dict[str, Any]:
    """Positions valued at the latest stored close, P/L and sell flags from the model."""
    now = now or datetime.now(UTC)
    acct = await get_account(db, user_id, account_id)
    positions = list(
        (await db.scalars(select(PaperPosition).where(PaperPosition.account_id == acct.id))).all()
    )
    ids = [p.security_id for p in positions]
    secs = {
        s.id: s for s in (await db.scalars(select(Security).where(Security.id.in_(ids or [-1]))))
    }
    prices = await latest_prices(db, ids)
    fx = FxTable(await load_fx_obs(db, now.date() - timedelta(days=30), now))
    pid = await _profile_for(db, acct)
    version = await _latest_version(db, pid) if pid is not None else None
    scores = await latest_scores(db, version.id, ids, now) if version else {}
    flags = sell_ratings(acct)
    rows: list[dict[str, Any]] = []
    invested = 0.0
    for p in positions:
        sec = secs[p.security_id]
        d, close = prices.get(p.security_id, (None, p.last_close or p.entry_price))
        r = fx.rate(sec.currency, acct.base_currency, now) or 1.0
        value = p.shares * close * r
        invested += value
        sc = scores.get(p.security_id)
        rows.append(
            {
                "security_id": sec.id,
                "symbol": display_symbol(sec.symbol, sec.market),
                "name": sec.name,
                "currency": sec.currency,
                "shares": p.shares,
                "entry_price": p.entry_price,
                "price": close,
                "price_date": d.isoformat() if d else None,
                "value": value,
                "cost": p.cost_base,
                "pnl": value - p.cost_base,
                "pnl_pct": (value / p.cost_base - 1) * 100 if p.cost_base else None,
                "opened_on": p.opened_on.isoformat(),
                "held_sessions": p.held_sessions,
                "rating": sc.rating if sc else None,
                "score": float(sc.composite) if sc else None,
                "score_date": sc.date.isoformat() if sc else None,
                "sell_flag": bool(sc and sc.rating in flags),
            }
        )
    for row in rows:
        row["weight_pct"] = row["value"] / (acct.cash + invested) * 100 if invested else 0.0
    realized = await db.scalar(
        select(func.coalesce(func.sum(PaperOrder.realized), 0.0)).where(
            PaperOrder.account_id == acct.id, PaperOrder.status == "filled"
        )
    )
    dividends = await db.scalar(
        select(func.coalesce(func.sum(PaperOrder.cash_change), 0.0)).where(
            PaperOrder.account_id == acct.id, PaperOrder.side == "dividend"
        )
    )
    equity = acct.cash + invested
    return {
        "account": account_out(acct),
        "positions": sorted(rows, key=lambda x: -x["value"]),
        "cash": acct.cash,
        "invested": invested,
        "equity": equity,
        "total_return_pct": (equity / acct.starting_cash - 1) * 100,
        "realized": float(realized or 0.0),
        "dividends": float(dividends or 0.0),
        "unrealized": sum(x["pnl"] for x in rows),
        "sell_ratings": list(flags),
        "model_version_id": version.id if version else None,
    }


def account_out(acct: PaperAccount) -> dict[str, Any]:
    return {
        "id": acct.id,
        "name": acct.name,
        "base_currency": acct.base_currency,
        "starting_cash": acct.starting_cash,
        "cash": acct.cash,
        "mode": acct.mode,
        "profile_id": acct.profile_id,
        "strategy": acct.strategy,
        "universe": acct.universe,
        "watchlist_id": acct.watchlist_id,
        "commission": acct.commission,
        "slippage_bps": acct.slippage_bps,
        "fx_fee_pct": acct.fx_fee_pct,
        "fractional": acct.fractional,
        "paused": acct.paused,
        "started_on": acct.started_on.isoformat(),
        "processed_through": acct.processed_through.isoformat() if acct.processed_through else None,
        "last_error": acct.last_error,
    }


async def orders_view(
    db: AsyncSession, user_id: int, account_id: int, limit: int = 200
) -> list[dict[str, Any]]:
    acct = await get_account(db, user_id, account_id)
    rows = (
        await db.execute(
            select(PaperOrder, Security)
            .join(Security, Security.id == PaperOrder.security_id)
            .where(PaperOrder.account_id == acct.id)
            .order_by(PaperOrder.created_at.desc(), PaperOrder.id.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": o.id,
            "symbol": display_symbol(s.symbol, s.market),
            "currency": s.currency,
            "side": o.side,
            "quantity": o.quantity,
            "status": o.status,
            "source": o.source,
            "reason": o.reason,
            "note": o.note,
            "created_at": o.created_at.isoformat(),
            "filled_at": o.filled_at.isoformat() if o.filled_at else None,
            "fill_price": o.fill_price,
            "fill_shares": o.fill_shares,
            "cash_change": o.cash_change,
            "commission": o.commission,
            "fx_rate": o.fx_rate,
            "realized": o.realized,
            "message": o.message,
        }
        for o, s in rows
    ]


async def performance(db: AsyncSession, user_id: int, account_id: int) -> dict[str, Any]:
    """The equity curve, the benchmarks rebased to the same start, and summary numbers."""
    acct = await get_account(db, user_id, account_id)
    eq = list(
        (
            await db.scalars(
                select(PaperEquity)
                .where(PaperEquity.account_id == acct.id)
                .order_by(PaperEquity.date)
            )
        ).all()
    )
    curve = [
        {"date": e.date.isoformat(), "equity": e.equity, "cash": e.cash, "invested": e.invested}
        for e in eq
    ]
    bench: dict[str, list[dict[str, Any]]] = {}
    if eq:
        start = eq[0].date
        fx = FxTable(await load_fx_obs(db, start - timedelta(days=14), datetime.now(UTC)))
        for m in Market:
            sym, market = parse_symbol(MARKETS[m].benchmark_symbol)
            sec = await db.scalar(
                select(Security).where(Security.symbol == sym, Security.market == market.value)
            )
            if sec is None:
                continue
            pts = (
                await db.execute(
                    select(PriceBar.date, PriceBar.close)
                    .where(
                        PriceBar.security_id == sec.id,
                        PriceBar.date >= start - timedelta(days=7),
                        PriceBar.date <= eq[-1].date,
                    )
                    .order_by(PriceBar.date)
                )
            ).all()
            series = []
            for d, close in pts:
                at = session_close_utc(sec.market, d)
                r = fx.rate(sec.currency, acct.base_currency, at)
                if r is not None:
                    series.append((d, float(close) * r))
            base_pts = [v for d, v in series if d < start]  # the close before day one
            if not base_pts and series:
                base_pts = [series[0][1]]
            if base_pts:
                b0 = base_pts[-1]
                bench[display_symbol(sec.symbol, sec.market)] = [
                    {"date": d.isoformat(), "value": acct.starting_cash * v / b0}
                    for d, v in series
                    if d >= start
                ]
    stats: dict[str, Any] = {}
    if eq:
        peak, mdd = acct.starting_cash, 0.0
        for e in eq:
            peak = max(peak, e.equity)
            mdd = min(mdd, e.equity / peak - 1)
        stats = {
            "total_return_pct": (eq[-1].equity / acct.starting_cash - 1) * 100,
            "max_drawdown_pct": mdd * 100,
            "sessions": len(eq),
        }
    sells = (
        await db.scalars(
            select(PaperOrder.realized).where(
                PaperOrder.account_id == acct.id,
                PaperOrder.status == "filled",
                PaperOrder.side == "sell",
            )
        )
    ).all()
    closed = [float(x) for x in sells if x is not None]
    if closed:
        stats["closed_trades"] = len(closed)
        stats["win_rate_pct"] = sum(1 for x in closed if x > 0) / len(closed) * 100
        stats["realized"] = sum(closed)
    return {"curve": curve, "benchmarks": bench, "stats": stats}


# ---------------------------------------------------------------- journal


async def journal(
    db: AsyncSession,
    user_id: int,
    account_id: int | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    stmt = (
        select(JournalEntry, Security, PaperAccount.name)
        .outerjoin(Security, Security.id == JournalEntry.security_id)
        .outerjoin(PaperAccount, PaperAccount.id == JournalEntry.account_id)
        .where(JournalEntry.user_id == user_id)
        .order_by(JournalEntry.created_at.desc(), JournalEntry.id.desc())
        .limit(limit)
    )
    if account_id is not None:
        stmt = stmt.where(JournalEntry.account_id == account_id)
    return [
        {
            "id": j.id,
            "account_id": j.account_id,
            "account": name,
            "symbol": display_symbol(s.symbol, s.market) if s else None,
            "order_id": j.order_id,
            "kind": j.kind,
            "title": j.title,
            "body": j.body,
            "tags": j.tags or [],
            "created_at": j.created_at.isoformat(),
            "updated_at": j.updated_at.isoformat(),
        }
        for j, s, name in (await db.execute(stmt)).all()
    ]


async def add_journal(
    db: AsyncSession,
    user_id: int,
    title: str,
    body: str | None,
    account_id: int | None = None,
    symbol: str | None = None,
    tags: list[str] | None = None,
    now: datetime | None = None,
) -> JournalEntry:
    now = now or datetime.now(UTC)
    if account_id is not None:
        await get_account(db, user_id, account_id)
    sec_id = None
    if symbol:
        try:
            sym, market = parse_symbol(symbol)
        except ValueError as exc:
            raise PaperError(str(exc)) from exc
        sec_id = await db.scalar(
            select(Security.id).where(Security.symbol == sym, Security.market == market.value)
        )
        if sec_id is None:
            raise PaperError(f"{symbol} isn't tracked yet: add it to a watchlist first.")
    j = JournalEntry(
        user_id=user_id,
        account_id=account_id,
        security_id=sec_id,
        kind="note",
        title=title,
        body=body,
        tags=tags or None,
        created_at=now,
        updated_at=now,
    )
    db.add(j)
    await db.commit()
    await db.refresh(j)
    return j


async def update_journal(
    db: AsyncSession,
    user_id: int,
    entry_id: int,
    title: str | None,
    body: str | None,
    tags: list[str] | None,
) -> JournalEntry:
    j = await db.get(JournalEntry, entry_id)
    if j is None or j.user_id != user_id:
        raise PaperError("Journal entry not found.")
    if title is not None:
        j.title = title
    if body is not None:
        j.body = body
    if tags is not None:
        j.tags = tags or None
    j.updated_at = datetime.now(UTC)
    await db.commit()
    return j


async def delete_journal(db: AsyncSession, user_id: int, entry_id: int) -> None:
    j = await db.get(JournalEntry, entry_id)
    if j is None or j.user_id != user_id:
        raise PaperError("Journal entry not found.")
    await db.delete(j)
    await db.commit()
