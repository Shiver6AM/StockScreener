"""Per-user watchlists. Every query is scoped to the logged-in user."""

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.db.models import (
    EarningsEvent,
    PriceBar,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import SymbolError, display_symbol
from stockscreener.providers.base import SymbolNotFoundError
from stockscreener.providers.router import PriceRouter, default_router
from stockscreener.securities import resolve_security
from stockscreener.technicals.signals import CONTINUOUS, signal_label

router = APIRouter(prefix="/watchlists", tags=["watchlists"])

DEFAULT_NAME = "My watchlist"
SUMMARY_SIGNALS = [
    "momentum.rsi14",
    "trend.price_vs_sma200",
    "relative.rs63",
    "range.pos52w",
    "fundamental.pe_vs_history",  # value = P/E
    "fundamental.revenue_growth",
    "news.sentiment_3d",
]


def get_price_router() -> PriceRouter:
    return default_router()


PriceRouterDep = Annotated[PriceRouter, Depends(get_price_router)]


class WatchlistOut(BaseModel):
    id: int
    name: str
    items: int


class WatchlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ItemCreate(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=500)


class ItemOut(BaseModel):
    security_id: int
    symbol: str
    name: str
    market: str
    currency: str
    note: str | None
    status: str  # ready | loading
    last_date: date | None
    last_close: float | None
    change_1d_pct: float | None
    signals: dict[str, float | None]
    recent_events: list[str]
    next_earnings: date | None = None


class WatchlistDetail(BaseModel):
    id: int
    name: str
    items: list[ItemOut]
    signal_labels: dict[str, str]


async def _owned(db: AsyncSession, user_id: int, watchlist_id: int) -> Watchlist:
    wl = await db.scalar(
        select(Watchlist).where(Watchlist.id == watchlist_id, Watchlist.user_id == user_id)
    )
    if wl is None:
        raise HTTPException(status_code=404, detail="Watchlist not found.")
    return wl


@router.get("")
async def list_watchlists(db: DbSession, user: CurrentUser) -> list[WatchlistOut]:
    rows = (
        await db.execute(
            select(Watchlist, func.count(WatchlistItem.id))
            .outerjoin(WatchlistItem, WatchlistItem.watchlist_id == Watchlist.id)
            .where(Watchlist.user_id == user.id)
            .group_by(Watchlist.id)
            .order_by(Watchlist.id)
        )
    ).all()
    if not rows:
        wl = Watchlist(user_id=user.id, name=DEFAULT_NAME)
        db.add(wl)
        await db.commit()
        return [WatchlistOut(id=wl.id, name=wl.name, items=0)]
    return [WatchlistOut(id=wl.id, name=wl.name, items=n) for wl, n in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_watchlist(db: DbSession, user: CurrentUser, body: WatchlistCreate) -> WatchlistOut:
    wl = Watchlist(user_id=user.id, name=body.name.strip())
    db.add(wl)
    try:
        await db.commit()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="You already have a list with that name."
        ) from exc
    return WatchlistOut(id=wl.id, name=wl.name, items=0)


@router.delete("/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watchlist(db: DbSession, user: CurrentUser, watchlist_id: int) -> None:
    wl = await _owned(db, user.id, watchlist_id)
    await db.delete(wl)
    await db.commit()


async def _item_summary(db: AsyncSession, item: WatchlistItem, sec: Security) -> ItemOut:
    last_two = (
        await db.execute(
            select(PriceBar.date, PriceBar.close)
            .where(PriceBar.security_id == sec.id)
            .order_by(PriceBar.date.desc())
            .limit(2)
        )
    ).all()
    sig_rows: dict[str, float | None] = dict.fromkeys(SUMMARY_SIGNALS)
    events: list[str] = []
    if last_two:
        latest = last_two[0].date
        for r in await db.scalars(
            select(Signal).where(
                Signal.security_id == sec.id,
                Signal.date == latest,
                Signal.signal_type.in_(SUMMARY_SIGNALS),
            )
        ):
            sig_rows[r.signal_type] = r.value
        recent = await db.scalars(
            select(Signal.signal_type)
            .where(
                Signal.security_id == sec.id,
                Signal.date >= latest - timedelta(days=7),
                Signal.signal_type.not_in([s.key for s in CONTINUOUS]),
                Signal.signal_type != "candle.doji",
            )
            .order_by(Signal.date.desc())
            .limit(5)
        )
        events = [signal_label(t) for t in recent]
    change = None
    if len(last_two) == 2 and last_two[1].close:
        change = round((last_two[0].close / last_two[1].close - 1) * 100, 2)
    next_earnings = await db.scalar(
        select(func.min(EarningsEvent.event_date)).where(
            EarningsEvent.security_id == sec.id,
            EarningsEvent.status == "upcoming",
            EarningsEvent.event_date >= date.today(),
        )
    )
    return ItemOut(
        security_id=sec.id,
        symbol=display_symbol(sec.symbol, sec.market),
        name=sec.name,
        market=sec.market,
        currency=sec.currency,
        note=item.note,
        status="ready" if last_two else "loading",
        last_date=last_two[0].date if last_two else None,
        last_close=last_two[0].close if last_two else None,
        change_1d_pct=change,
        signals=sig_rows,
        recent_events=events,
        next_earnings=next_earnings,
    )


@router.get("/{watchlist_id}")
async def get_watchlist(db: DbSession, user: CurrentUser, watchlist_id: int) -> WatchlistDetail:
    wl = await _owned(db, user.id, watchlist_id)
    rows = (
        await db.execute(
            select(WatchlistItem, Security)
            .join(Security, Security.id == WatchlistItem.security_id)
            .where(WatchlistItem.watchlist_id == wl.id)
            .order_by(Security.market, Security.symbol)
        )
    ).all()
    return WatchlistDetail(
        id=wl.id,
        name=wl.name,
        items=[await _item_summary(db, item, sec) for item, sec in rows],
        signal_labels={k: signal_label(k) for k in SUMMARY_SIGNALS},
    )


@router.post("/{watchlist_id}/items", status_code=status.HTTP_201_CREATED)
async def add_item(
    db: DbSession, user: CurrentUser, watchlist_id: int, body: ItemCreate, prices: PriceRouterDep
) -> ItemOut:
    wl = await _owned(db, user.id, watchlist_id)
    try:
        sec = await resolve_security(db, prices, body.symbol)
    except SymbolError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SymbolNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Couldn't find {body.symbol.strip().upper()} at our data "
            "providers. Check the symbol (Canadian stocks end in .TO).",
        ) from exc
    item = WatchlistItem(watchlist_id=wl.id, security_id=sec.id, note=body.note)
    db.add(item)
    try:
        await db.commit()
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Already on this watchlist.") from exc
    has_bars = await db.scalar(select(PriceBar.date).where(PriceBar.security_id == sec.id).limit(1))
    if has_bars is None:
        await enqueue("backfill_security", sec.id, job_id=f"backfill-{sec.id}")
    return await _item_summary(db, item, sec)


@router.delete("/{watchlist_id}/items/{security_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_item(
    db: DbSession, user: CurrentUser, watchlist_id: int, security_id: int
) -> None:
    wl = await _owned(db, user.id, watchlist_id)
    item = await db.scalar(
        select(WatchlistItem).where(
            WatchlistItem.watchlist_id == wl.id, WatchlistItem.security_id == security_id
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Not on this watchlist.")
    await db.delete(item)
    await db.commit()
