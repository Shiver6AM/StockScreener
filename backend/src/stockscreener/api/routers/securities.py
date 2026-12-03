"""Securities: search, details, chart data (prices + indicators + events) and signals."""

from datetime import date, timedelta
from typing import Annotated, Any

import polars as pl
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.db.models import PriceBar, Security, Signal, UniverseList, UniverseMember
from stockscreener.ingestion.signals import benchmark_bars
from stockscreener.markets import Market, SymbolError, display_symbol
from stockscreener.prices import load_bars, with_adjusted_close
from stockscreener.securities import find_security
from stockscreener.technicals.indicators import INDICATORS, compute_indicators
from stockscreener.technicals.patterns import (
    detect_events,
    event_description,
    event_label,
    hit_rates,
)
from stockscreener.technicals.signals import CONTINUOUS, signal_label

router = APIRouter(prefix="/securities", tags=["securities"])


class SecurityOut(BaseModel):
    id: int
    symbol: str
    name: str
    market: str
    currency: str
    sector: str | None
    industry: str | None


class SecurityDetail(SecurityOut):
    last_date: date | None
    last_close: float | None
    change_1d_pct: float | None
    history_days: int
    lists: list[str]


def to_out(sec: Security) -> SecurityOut:
    return SecurityOut(
        id=sec.id,
        symbol=display_symbol(sec.symbol, sec.market),
        name=sec.name,
        market=sec.market,
        currency=sec.currency,
        sector=sec.sector,
        industry=sec.industry,
    )


async def get_security_or_404(db: DbSession, symbol: str) -> Security:
    try:
        sec = await find_security(db, symbol)
    except SymbolError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if sec is None:
        raise HTTPException(status_code=404, detail=f"{symbol} isn't tracked yet.")
    return sec


@router.get("/search")
async def search(
    db: DbSession, _user: CurrentUser, q: Annotated[str, Query(min_length=1, max_length=50)]
) -> list[SecurityOut]:
    text = q.strip().upper().removesuffix(".TO").replace("-", ".")
    stmt = (
        select(Security)
        .where(or_(Security.symbol.startswith(text), Security.name.ilike(f"%{q.strip()}%")))
        .order_by((Security.symbol == text).desc(), Security.symbol)
        .limit(20)
    )
    return [to_out(s) for s in await db.scalars(stmt)]


@router.get("/{symbol}")
async def detail(db: DbSession, _user: CurrentUser, symbol: str) -> SecurityDetail:
    sec = await get_security_or_404(db, symbol)
    last_two = (
        await db.execute(
            select(PriceBar.date, PriceBar.close)
            .where(PriceBar.security_id == sec.id)
            .order_by(PriceBar.date.desc())
            .limit(2)
        )
    ).all()
    count = await db.scalar(
        select(func.count()).select_from(PriceBar).where(PriceBar.security_id == sec.id)
    )
    lists = (
        await db.scalars(
            select(UniverseList.name)
            .join(UniverseMember, UniverseMember.list_id == UniverseList.id)
            .where(UniverseMember.security_id == sec.id, UniverseMember.valid_to.is_(None))
        )
    ).all()
    change = None
    if len(last_two) == 2 and last_two[1].close:
        change = round((last_two[0].close / last_two[1].close - 1) * 100, 2)
    return SecurityDetail(
        **to_out(sec).model_dump(),
        last_date=last_two[0].date if last_two else None,
        last_close=last_two[0].close if last_two else None,
        change_1d_pct=change,
        history_days=count or 0,
        lists=list(lists),
    )


def _col(df: pl.DataFrame, name: str) -> list[Any]:
    return [None if v is None else round(v, 6) for v in df.get_column(name).to_list()]


@router.get("/{symbol}/chart")
async def chart(
    db: DbSession,
    _user: CurrentUser,
    symbol: str,
    days: Annotated[int, Query(ge=20, le=7400)] = 365,
) -> dict[str, Any]:
    """Prices, indicators and detected events for the last `days` calendar days.
    Indicators are computed on the full history so long averages are warmed up."""
    sec = await get_security_or_404(db, symbol)
    bars = await load_bars(db, sec.id)
    if bars.is_empty():
        return {"symbol": display_symbol(sec.symbol, sec.market), "dates": [], "status": "loading"}
    ind = compute_indicators(
        with_adjusted_close(bars), await benchmark_bars(db, Market(sec.market))
    )
    events = detect_events(ind)
    start = ind.get_column("date").max() - timedelta(days=days)  # type: ignore[operator]
    view = ind.filter(pl.col("date") >= start)
    ev_view = events.filter(pl.col("date") >= start)
    return {
        "symbol": display_symbol(sec.symbol, sec.market),
        "currency": sec.currency,
        "status": "ready",
        "dates": [d.isoformat() for d in view.get_column("date").to_list()],
        **{c: _col(view, c) for c in ("open", "high", "low", "close", "adj_close")},
        "volume": view.get_column("volume").to_list(),
        "indicators": {k: _col(view, k) for k in INDICATORS},
        "indicator_labels": INDICATORS,
        "events": [
            {
                **e,
                "date": e["date"].isoformat(),
                "label": event_label(e["event"]),
                "description": event_description(e["event"]),
            }
            for e in ev_view.to_dicts()
        ],
    }


@router.get("/{symbol}/signals")
async def signals(db: DbSession, _user: CurrentUser, symbol: str) -> dict[str, Any]:
    """Latest continuous signal readings, recent events and historical event hit rates."""
    sec = await get_security_or_404(db, symbol)
    latest_date = await db.scalar(
        select(func.max(Signal.date)).where(
            Signal.security_id == sec.id, Signal.signal_type.in_([s.key for s in CONTINUOUS])
        )
    )
    current = []
    if latest_date:
        rows = await db.scalars(
            select(Signal).where(
                Signal.security_id == sec.id,
                Signal.date == latest_date,
                Signal.signal_type.in_([s.key for s in CONTINUOUS]),
            )
        )
        order = {s.key: i for i, s in enumerate(CONTINUOUS)}
        current = sorted(
            (
                {
                    "signal_type": r.signal_type,
                    "label": signal_label(r.signal_type),
                    "group": r.signal_type.split(".")[0],
                    "value": r.value,
                    "score": round(r.score, 3),
                }
                for r in rows
            ),
            key=lambda x: order.get(str(x["signal_type"]), 99),
        )
    since = (latest_date or date.today()) - timedelta(days=90)
    recent = await db.scalars(
        select(Signal)
        .where(
            Signal.security_id == sec.id,
            Signal.date >= since,
            Signal.signal_type.not_in([s.key for s in CONTINUOUS]),
        )
        .order_by(Signal.date.desc())
        .limit(50)
    )
    bars = await load_bars(db, sec.id)
    rates: list[dict[str, Any]] = []
    if bars.height:
        ind = compute_indicators(with_adjusted_close(bars))
        rates = [
            {**r, "label": event_label(r["event"])}
            for r in hit_rates(ind, detect_events(ind)).to_dicts()
        ]
    return {
        "symbol": display_symbol(sec.symbol, sec.market),
        "as_of": latest_date.isoformat() if latest_date else None,
        "current": current,
        "recent_events": [
            {
                "date": e.date.isoformat(),
                "signal_type": e.signal_type,
                "label": signal_label(e.signal_type),
                "score": round(e.score, 3),
            }
            for e in recent
        ],
        "hit_rates": rates,
        "hit_rate_note": (
            "Share of past occurrences in this stock's history where the price moved in the "
            "signal's direction over the next 10 trading days. Descriptive only."
        ),
    }
