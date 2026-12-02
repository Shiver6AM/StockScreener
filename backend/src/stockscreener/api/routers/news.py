"""News feeds and the news source registry (admins edit sources; everyone can read)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from stockscreener.api.deps import AdminUser, CurrentUser, DbSession
from stockscreener.api.routers.securities import get_security_or_404
from stockscreener.db.models import (
    NewsAuthor,
    NewsItem,
    NewsItemLink,
    NewsSource,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import display_symbol
from stockscreener.news.events import EVENT_BY_KEY
from stockscreener.providers.base import ProviderError
from stockscreener.providers.news import RssFetcher

router = APIRouter(tags=["news"])


def _item_out(
    item: NewsItem, source: NewsSource, author: str | None, symbols: list[str]
) -> dict[str, Any]:
    return {
        "id": item.id,
        "title": item.title,
        "summary": item.summary,
        "url": item.url,
        "source": source.name,
        "source_category": source.category,
        "author": author,
        "published_at": (item.published_at or item.available_at).isoformat(),
        "sentiment": item.sentiment,
        "sentiment_confidence": item.sentiment_confidence,
        "sentiment_model": item.sentiment_model,
        "events": [EVENT_BY_KEY[e].label for e in (item.event_types or []) if e in EVENT_BY_KEY],
        "symbols": symbols,
        "duplicate": item.dup_of is not None,
    }


async def _items(
    db: DbSession,
    security_ids: list[int] | None,
    days: int,
    limit: int,
    sentiment: str | None,
    include_duplicates: bool,
) -> list[dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=days)
    stmt = (
        select(NewsItem, NewsSource, NewsAuthor.name)
        .join(NewsSource, NewsSource.id == NewsItem.source_id)
        .outerjoin(NewsAuthor, NewsAuthor.id == NewsItem.author_id)
        .where(NewsItem.available_at >= since)
    )
    if security_ids is not None:
        linked = select(NewsItemLink.item_id).where(NewsItemLink.security_id.in_(security_ids))
        stmt = stmt.where(NewsItem.id.in_(linked))
    if not include_duplicates:
        stmt = stmt.where(NewsItem.dup_of.is_(None))
    if sentiment == "positive":
        stmt = stmt.where(NewsItem.sentiment > 0.2)
    elif sentiment == "negative":
        stmt = stmt.where(NewsItem.sentiment < -0.2)
    rows = (await db.execute(stmt.order_by(NewsItem.available_at.desc()).limit(limit))).all()
    ids = [r[0].id for r in rows]
    syms: dict[int, list[str]] = {}
    if ids:
        for item_id, sym, market in (
            await db.execute(
                select(NewsItemLink.item_id, Security.symbol, Security.market)
                .join(Security, Security.id == NewsItemLink.security_id)
                .where(NewsItemLink.item_id.in_(ids))
                .order_by(NewsItemLink.relevance.desc())
            )
        ).all():
            syms.setdefault(item_id, []).append(display_symbol(sym, market))
    return [_item_out(item, src, author, syms.get(item.id, [])) for item, src, author in rows]


@router.get("/news")
async def news_feed(
    db: DbSession,
    user: CurrentUser,
    scope: Literal["watchlist", "all"] = "watchlist",
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    sentiment: Literal["positive", "negative"] | None = None,
) -> list[dict[str, Any]]:
    ids = None
    if scope == "watchlist":
        ids = list(
            (
                await db.scalars(
                    select(WatchlistItem.security_id)
                    .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
                    .where(Watchlist.user_id == user.id)
                )
            ).all()
        )
    return await _items(db, ids, days, limit, sentiment, include_duplicates=False)


@router.get("/securities/{symbol}/news")
async def security_news(
    db: DbSession,
    _user: CurrentUser,
    symbol: str,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    items = await _items(db, [sec.id], days, 200, None, include_duplicates=False)
    since = datetime.now(UTC).date() - timedelta(days=days)
    series = (
        await db.execute(
            select(Signal.date, Signal.value)
            .where(
                Signal.security_id == sec.id,
                Signal.signal_type == "news.sentiment_3d",
                Signal.date >= since,
            )
            .order_by(Signal.date)
        )
    ).all()
    return {
        "symbol": display_symbol(sec.symbol, sec.market),
        "items": items,
        "sentiment_3d": [{"date": d.isoformat(), "value": v} for d, v in series],
    }


class SourceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    url: HttpUrl
    category: Literal["news", "press", "analysis", "blog"] = "news"
    region: Literal["US", "CA", "GLOBAL"] = "US"
    weight: float = Field(default=1.0, ge=0, le=5)


class SourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    enabled: bool | None = None
    weight: float | None = Field(default=None, ge=0, le=5)
    category: Literal["news", "press", "analysis", "blog"] | None = None
    region: Literal["US", "CA", "GLOBAL"] | None = None


def _source_out(s: NewsSource, recent: int) -> dict[str, Any]:
    return {
        "id": s.id,
        "kind": s.kind,
        "name": s.name,
        "url": s.url,
        "category": s.category,
        "region": s.region,
        "weight": s.weight,
        "enabled": s.enabled,
        "last_fetched_at": s.last_fetched_at.isoformat() if s.last_fetched_at else None,
        "last_status": s.last_status,
        "consecutive_failures": s.consecutive_failures,
        "items_total": s.items_total,
        "items_7d": recent,
    }


@router.get("/news/sources")
async def list_sources(db: DbSession, _user: CurrentUser) -> list[dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=7)
    counts = dict(
        (
            await db.execute(
                select(NewsItem.source_id, func.count())
                .where(NewsItem.available_at >= since)
                .group_by(NewsItem.source_id)
            )
        ).all()
    )
    sources = (
        await db.scalars(select(NewsSource).order_by(NewsSource.region, NewsSource.name))
    ).all()
    return [_source_out(s, counts.get(s.id, 0)) for s in sources]


@router.post("/news/sources", status_code=status.HTTP_201_CREATED)
async def add_source(db: DbSession, _admin: AdminUser, body: SourceIn) -> dict[str, Any]:
    url = str(body.url)
    try:
        items = await RssFetcher().fetch(url)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=f"Couldn't read that feed: {exc}") from exc
    if not items:
        raise HTTPException(status_code=422, detail="That feed has no items.")
    src = NewsSource(
        kind="rss",
        name=body.name.strip(),
        url=url,
        category=body.category,
        region=body.region,
        weight=body.weight,
        enabled=True,
        last_status=f"ok ({len(items)} items when added)",
    )
    db.add(src)
    try:
        await db.commit()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="A source with that name already exists."
        ) from exc
    return _source_out(src, 0)


@router.patch("/news/sources/{source_id}")
async def update_source(
    db: DbSession, _admin: AdminUser, source_id: int, body: SourcePatch
) -> dict[str, Any]:
    src = await db.get(NewsSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Source not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(src, k, v)
    if body.enabled:
        src.consecutive_failures = 0
    await db.commit()
    return _source_out(src, 0)


@router.delete("/news/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(db: DbSession, _admin: AdminUser, source_id: int) -> None:
    src = await db.get(NewsSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Source not found.")
    await db.delete(src)
    await db.commit()


class AuthorPatch(BaseModel):
    weight: float | None = Field(default=None, ge=0, le=5)
    muted: bool | None = None


@router.get("/news/sources/{source_id}/authors")
async def list_authors(db: DbSession, _user: CurrentUser, source_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(NewsAuthor, func.count(NewsItem.id))
            .outerjoin(NewsItem, NewsItem.author_id == NewsAuthor.id)
            .where(NewsAuthor.source_id == source_id)
            .group_by(NewsAuthor.id)
            .order_by(func.count(NewsItem.id).desc())
            .limit(200)
        )
    ).all()
    return [
        {"id": a.id, "name": a.name, "weight": a.weight, "muted": a.muted, "items": n}
        for a, n in rows
    ]


@router.patch("/news/authors/{author_id}")
async def update_author(
    db: DbSession, _admin: AdminUser, author_id: int, body: AuthorPatch
) -> dict[str, Any]:
    a = await db.get(NewsAuthor, author_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Author not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(a, k, v)
    await db.commit()
    return {"id": a.id, "name": a.name, "weight": a.weight, "muted": a.muted}
