"""Weekly credibility job: score every account and community on its past calls.

Uses the last year of posts with a clear tone about one stock (link relevance >= 0.5, not
spam). Each run stores a snapshot per account/community (kept: the signals for a past day use
the snapshot known then) and updates the current figures shown on the leaderboard.
"""

from datetime import UTC, datetime, timedelta

import polars as pl
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import (
    Security,
    SocialAuthor,
    SocialCredibility,
    SocialPost,
    SocialPostLink,
    SocialSource,
)
from stockscreener.ingestion.signals import benchmark_bars
from stockscreener.markets import Market, session_close_utc
from stockscreener.prices import load_bars, with_adjusted_close
from stockscreener.social.credibility import Call, Series, credibility, direction_of, outcomes
from stockscreener.social.spam import IGNORE_AT

LOOKBACK_DAYS = 365
MIN_RELEVANCE = 0.5


def _series(bars: pl.DataFrame, market: Market) -> Series:
    if bars.is_empty():
        return []
    adj = bars if "adj_close" in bars.columns else with_adjusted_close(bars)
    return [
        (session_close_utc(market, d), float(c))
        for d, c in adj.select("date", "adj_close").iter_rows()
        if c is not None
    ]


async def update_credibility(db: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    rows = (
        await db.execute(
            select(
                SocialPost.author_id,
                SocialPost.source_id,
                SocialPost.available_at,
                SocialPost.sentiment,
                SocialPostLink.security_id,
            )
            .join(SocialPostLink, SocialPostLink.post_id == SocialPost.id)
            .where(
                SocialPost.available_at >= now - timedelta(days=LOOKBACK_DAYS),
                SocialPost.available_at <= now,
                SocialPost.sentiment.is_not(None),
                SocialPost.spam_score < IGNORE_AT,
                SocialPostLink.relevance >= MIN_RELEVANCE,
            )
        )
    ).all()
    calls: list[Call] = []
    for author_id, source_id, at, sent, sec_id in rows:
        d = direction_of(float(sent or 0.0))
        if d == 0:
            continue
        calls.append(Call(("source", source_id), sec_id, at, d))
        if author_id is not None:
            calls.append(Call(("author", author_id), sec_id, at, d))
    sec_ids = {c.security_id for c in calls}
    prices: dict[int, Series] = {}
    bench_of: dict[int, Series] = {}
    bench_cache: dict[Market, Series] = {}
    since = (now - timedelta(days=LOOKBACK_DAYS + 30)).date()
    for sec in (await db.scalars(select(Security).where(Security.id.in_(sec_ids)))).all():
        market = Market(sec.market)
        bars = await load_bars(db, sec.id)
        prices[sec.id] = [p for p in _series(bars, market) if p[0].date() >= since]
        if market not in bench_cache:
            b = await benchmark_bars(db, market)
            bench_cache[market] = _series(b, market) if b is not None else []
        bench_of[sec.id] = bench_cache[market]
    cred = credibility(outcomes(calls, prices, bench_of), as_of=now)
    n_authors = n_sources = 0
    for key, c in cred.items():
        kind, eid = str(key[0]), int(key[1])  # type: ignore[index]
        n_authors += kind == "author"
        n_sources += kind == "source"
        db.add(
            SocialCredibility(
                kind=kind,
                entity_id=eid,
                computed_at=now,
                calls=c.calls,
                right=c.right,
                hit_rate=c.hit_rate,
                score=c.score,
                avg_excess=c.avg_excess,
                weight=c.weight,
            )
        )
        model = SocialAuthor if kind == "author" else SocialSource
        await db.execute(
            update(model)
            .where(model.id == eid)
            .values(credibility=c.score, credibility_weight=c.weight, calls=c.calls)
        )
    await db.commit()
    return {
        "calls": len(calls),
        "authors_scored": n_authors,
        "communities_scored": n_sources,
    }
