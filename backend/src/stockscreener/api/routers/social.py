"""Social posts, the community registry and the credibility leaderboard (admins edit
communities and accounts; everyone can read)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from stockscreener.api.deps import AdminUser, CurrentUser, DbSession
from stockscreener.api.routers.securities import get_security_or_404
from stockscreener.db.models import (
    Security,
    Signal,
    SocialAuthor,
    SocialPost,
    SocialPostLink,
    SocialSource,
)
from stockscreener.markets import display_symbol
from stockscreener.providers.social.reddit import resolve_mode, valid_community
from stockscreener.social.credibility import MIN_CALLS_SHOWN
from stockscreener.social.spam import FLAG_LABELS, IGNORE_AT

router = APIRouter(tags=["social"])


def _post_out(
    p: SocialPost, src: SocialSource, author: str | None, symbols: list[str]
) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.title,
        "body": (p.body or "")[:400] or None,
        "url": p.url,
        "community": f"r/{src.community}",
        "author": author,
        "posted_at": p.available_at.isoformat(),
        "votes": p.votes,
        "comments": p.comments,
        "sentiment": p.sentiment,
        "spam_score": p.spam_score,
        "flags": [FLAG_LABELS.get(f, f) for f in (p.spam_flags or [])],
        "ignored": p.spam_score >= IGNORE_AT,
        "symbols": symbols,
    }


async def _posts(
    db: DbSession, security_ids: list[int] | None, days: int, limit: int, flagged_only: bool
) -> list[dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=days)
    stmt = (
        select(SocialPost, SocialSource, SocialAuthor.handle)
        .join(SocialSource, SocialSource.id == SocialPost.source_id)
        .outerjoin(SocialAuthor, SocialAuthor.id == SocialPost.author_id)
        .where(SocialPost.available_at >= since)
    )
    if security_ids is not None:
        linked = select(SocialPostLink.post_id).where(SocialPostLink.security_id.in_(security_ids))
        stmt = stmt.where(SocialPost.id.in_(linked))
    if flagged_only:
        stmt = stmt.where(SocialPost.spam_score > 0)
    rows = (await db.execute(stmt.order_by(SocialPost.available_at.desc()).limit(limit))).all()
    ids = [r[0].id for r in rows]
    syms: dict[int, list[str]] = {}
    if ids:
        for post_id, sym, market in (
            await db.execute(
                select(SocialPostLink.post_id, Security.symbol, Security.market)
                .join(Security, Security.id == SocialPostLink.security_id)
                .where(SocialPostLink.post_id.in_(ids))
                .order_by(SocialPostLink.relevance.desc())
            )
        ).all():
            syms.setdefault(post_id, []).append(display_symbol(sym, market))
    return [_post_out(p, s, a, syms.get(p.id, [])) for p, s, a in rows]


@router.get("/social/posts")
async def social_feed(
    db: DbSession,
    _user: CurrentUser,
    days: Annotated[int, Query(ge=1, le=90)] = 3,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    flagged: bool = False,
) -> list[dict[str, Any]]:
    return await _posts(db, None, days, limit, flagged)


@router.get("/securities/{symbol}/social")
async def security_social(
    db: DbSession,
    _user: CurrentUser,
    symbol: str,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    posts = await _posts(db, [sec.id], days, 200, False)
    since = datetime.now(UTC).date() - timedelta(days=days)
    rows = (
        await db.execute(
            select(Signal.signal_type, Signal.date, Signal.value, Signal.score)
            .where(
                Signal.security_id == sec.id,
                Signal.signal_type.startswith("social."),
                Signal.date >= since,
            )
            .order_by(Signal.date)
        )
    ).all()
    series: dict[str, list[dict[str, Any]]] = {}
    for t, d, v, sc in rows:
        series.setdefault(t, []).append({"date": d.isoformat(), "value": v, "score": sc})
    return {"symbol": display_symbol(sec.symbol, sec.market), "posts": posts, "signals": series}


# --- communities ------------------------------------------------------------------------
class CommunityIn(BaseModel):
    community: str = Field(min_length=2, max_length=21)
    region: Literal["US", "CA", "GLOBAL"] = "US"
    weight: float = Field(default=1.0, ge=0, le=5)


class CommunityPatch(BaseModel):
    enabled: bool | None = None
    weight: float | None = Field(default=None, ge=0, le=5)
    region: Literal["US", "CA", "GLOBAL"] | None = None


def _source_out(s: SocialSource, recent: int) -> dict[str, Any]:
    return {
        "id": s.id,
        "platform": s.platform,
        "community": s.community,
        "name": f"r/{s.community}" if s.platform == "reddit" else s.community,
        "region": s.region,
        "weight": s.weight,
        "enabled": s.enabled,
        "credibility": s.credibility,
        "credibility_weight": s.credibility_weight,
        "calls": s.calls,
        "last_fetched_at": s.last_fetched_at.isoformat() if s.last_fetched_at else None,
        "last_status": s.last_status,
        "consecutive_failures": s.consecutive_failures,
        "posts_total": s.items_total,
        "posts_7d": recent,
    }


@router.get("/social/sources")
async def list_communities(db: DbSession, _user: CurrentUser) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=7)
    counts = dict(
        (
            await db.execute(
                select(SocialPost.source_id, func.count())
                .where(SocialPost.available_at >= since)
                .group_by(SocialPost.source_id)
            )
        ).all()
    )
    sources = (
        await db.scalars(select(SocialSource).order_by(SocialSource.region, SocialSource.community))
    ).all()
    return {
        "mode": resolve_mode(),
        "sources": [_source_out(s, counts.get(s.id, 0)) for s in sources],
    }


@router.post("/social/sources", status_code=status.HTTP_201_CREATED)
async def add_community(db: DbSession, _admin: AdminUser, body: CommunityIn) -> dict[str, Any]:
    name = body.community.strip().removeprefix("r/")
    if not valid_community(name):
        raise HTTPException(status_code=422, detail="Subreddit names are 2-21 letters/digits/_.")
    src = SocialSource(platform="reddit", community=name, region=body.region, weight=body.weight)
    db.add(src)
    try:
        await db.commit()
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="That community is already listed.") from exc
    return _source_out(src, 0)


@router.patch("/social/sources/{source_id}")
async def update_community(
    db: DbSession, _admin: AdminUser, source_id: int, body: CommunityPatch
) -> dict[str, Any]:
    src = await db.get(SocialSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Community not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(src, k, v)
    if body.enabled:
        src.consecutive_failures = 0
    await db.commit()
    return _source_out(src, 0)


@router.delete("/social/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_community(db: DbSession, _admin: AdminUser, source_id: int) -> None:
    src = await db.get(SocialSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Community not found.")
    await db.delete(src)
    await db.commit()


# --- accounts / leaderboard --------------------------------------------------------------
class AuthorPatch(BaseModel):
    muted: bool | None = None
    weight_override: float | None = Field(default=None, ge=0, le=5)
    clear_override: bool = False


def _author_out(a: SocialAuthor) -> dict[str, Any]:
    return {
        "id": a.id,
        "platform": a.platform,
        "handle": a.handle,
        "credibility": a.credibility,
        "credibility_weight": a.credibility_weight,
        "weight_override": a.weight_override,
        "weight_used": a.weight_override
        if a.weight_override is not None
        else (a.credibility_weight or 1.0),
        "calls": a.calls,
        "posts": a.posts_total,
        "flagged_posts": a.flagged_total,
        "account_created_at": a.account_created_at.isoformat() if a.account_created_at else None,
        "karma": a.karma,
        "muted": a.muted,
    }


@router.get("/social/leaderboard")
async def leaderboard(
    db: DbSession,
    _user: CurrentUser,
    order: Literal["best", "worst", "active", "flagged"] = "best",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> dict[str, Any]:
    stmt = select(SocialAuthor)
    if order in ("best", "worst"):
        stmt = stmt.where(SocialAuthor.calls >= MIN_CALLS_SHOWN)
        col = SocialAuthor.credibility
        stmt = stmt.order_by(
            col.desc() if order == "best" else col.asc(), SocialAuthor.calls.desc()
        )
    elif order == "active":
        stmt = stmt.order_by(SocialAuthor.posts_total.desc())
    else:
        stmt = stmt.where(SocialAuthor.flagged_total > 0).order_by(
            SocialAuthor.flagged_total.desc()
        )
    authors = (await db.scalars(stmt.limit(limit))).all()
    sources = (
        await db.scalars(
            select(SocialSource).order_by(SocialSource.credibility.desc().nulls_last())
        )
    ).all()
    return {
        "min_calls": MIN_CALLS_SHOWN,
        "authors": [_author_out(a) for a in authors],
        "communities": [_source_out(s, 0) for s in sources],
    }


@router.patch("/social/authors/{author_id}")
async def update_author(
    db: DbSession, _admin: AdminUser, author_id: int, body: AuthorPatch
) -> dict[str, Any]:
    a = await db.get(SocialAuthor, author_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Account not found.")
    if body.muted is not None:
        a.muted = body.muted
    if body.clear_override:
        a.weight_override = None
    elif body.weight_override is not None:
        a.weight_override = body.weight_override
    await db.commit()
    return _author_out(a)
