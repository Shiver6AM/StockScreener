"""Social ingestion: fetch each community's newest posts, keep the ones about tracked stocks,
check them for spam, score their tone and link them to the stocks.

Only posts that mention a tracked stock are stored, and only what the signals need (title,
the start of the text, author, time, votes). Posts already stored are skipped, so running
it often is cheap; the provider caches each community for 10 minutes.
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    SocialAuthor,
    SocialPost,
    SocialPostLink,
    SocialSource,
)
from stockscreener.ingestion.news import _candidates, available_time
from stockscreener.ingestion.tracking import save_usage
from stockscreener.news.dedup import simhash
from stockscreener.news.linking import Link
from stockscreener.news.sentiment import SentimentModel, get_model
from stockscreener.providers.base import ProviderError
from stockscreener.providers.social import SocialProvider
from stockscreener.social.linking import SocialLinker
from stockscreener.social.posts import RawPost
from stockscreener.social.spam import COORDINATED_WINDOW, FLAGGED_AT, check_post, is_coordinated

log = logging.getLogger(__name__)

PAUSE_AFTER_FAILURES = 20
# (subreddit, region): SPEC §2.1. Admins can add, disable or re-weight them in the UI.
DEFAULT_COMMUNITIES: list[tuple[str, str]] = [
    ("stocks", "US"),
    ("investing", "US"),
    ("wallstreetbets", "US"),
    ("SecurityAnalysis", "US"),
    ("CanadianInvestor", "CA"),
]


@dataclass
class SocialReport:
    mode: str = ""
    fetched: Counter[str] = field(default_factory=Counter)
    seen: int = 0
    new_posts: int = 0
    links: int = 0
    flagged: int = 0
    author_lookups: int = 0
    failures: dict[str, str] = field(default_factory=dict)
    sentiment_model: str = ""
    affected_security_ids: set[int] = field(default_factory=set)


async def ensure_default_sources(db: AsyncSession, platform: str = "reddit") -> int:
    """Seed the default communities on a fresh install only (admins may delete them)."""
    if await db.scalar(select(SocialSource.id).limit(1)) is not None:
        return 0
    for community, region in DEFAULT_COMMUNITIES:
        db.add(SocialSource(platform=platform, community=community, region=region))
    await db.commit()
    return len(DEFAULT_COMMUNITIES)


class _Authors:
    """Find-or-create accounts, checking new ones' age and karma (API mode, capped)."""

    def __init__(self, db: AsyncSession, provider: SocialProvider, lookups: int) -> None:
        self.db, self.provider, self.lookups_left = db, provider, lookups
        self.cache: dict[str, SocialAuthor] = {}
        self.done = 0

    async def get(self, handle: str | None, now: datetime) -> SocialAuthor | None:
        if not handle:
            return None
        if handle in self.cache:
            return self.cache[handle]
        a = await self.db.scalar(
            select(SocialAuthor).where(
                SocialAuthor.platform == self.provider.platform, SocialAuthor.handle == handle
            )
        )
        if a is None:
            a = SocialAuthor(platform=self.provider.platform, handle=handle, first_seen_at=now)
            self.db.add(a)
        if a.info_checked_at is None and self.lookups_left > 0:
            self.lookups_left -= 1
            try:
                info = await self.provider.author_info(handle)
            except ProviderError as exc:
                log.info("account check for %s failed: %s", handle, exc)
                info = None
            if info is not None:
                a.account_created_at, a.karma = info.created_at, info.karma
                a.info_checked_at = now
                self.done += 1
        self.cache[handle] = a
        return a


async def store_posts(
    db: AsyncSession,
    source: SocialSource,
    raw: list[RawPost],
    linker: SocialLinker,
    model: SentimentModel,
    authors: _Authors,
    report: SocialReport,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    report.seen += len(raw)
    ids = [r.external_id for r in raw]
    known = set(
        (
            await db.scalars(
                select(SocialPost.external_id).where(
                    SocialPost.platform == source.platform, SocialPost.external_id.in_(ids)
                )
            )
        ).all()
    )
    todo: list[tuple[RawPost, list[Link]]] = []
    seen: set[str] = set()
    for r in raw:
        if r.external_id in known or r.external_id in seen or r.pinned:
            continue
        seen.add(r.external_id)
        links = linker.link(r.title, r.body, source.community)
        if links:
            todo.append((r, links))
    if not todo:
        return
    recent_rows = (
        await db.execute(
            select(SocialPost.simhash, SocialAuthor.handle, SocialPost.available_at)
            .outerjoin(SocialAuthor, SocialAuthor.id == SocialPost.author_id)
            .where(SocialPost.available_at >= now - COORDINATED_WINDOW * 2)
        )
    ).all()
    recent: list[tuple[int, str | None, datetime]] = [(h, a, t) for h, a, t in recent_rows]
    results = model.score([f"{r.title}. {r.body or ''}"[:512] for r, _ in todo])
    for (r, links), res in zip(todo, results, strict=True):
        avail = available_time(r.created_at, now)
        author = await authors.get(r.author, now)
        h = simhash(f"{r.title} {r.body or ''}"[:600])
        check = check_post(
            r.title,
            r.body,
            avail,
            author.account_created_at if author else None,
            author.karma if author else None,
            len(links),
            coordinated=is_coordinated(h, r.author, avail, recent),
        )
        recent.append((h, r.author, avail))
        if author is not None:
            await db.flush()
            author.posts_total = (author.posts_total or 0) + 1
            if check.score >= FLAGGED_AT:
                author.flagged_total = (author.flagged_total or 0) + 1
        post = SocialPost(
            platform=source.platform,
            external_id=r.external_id[:40],
            source_id=source.id,
            author_id=author.id if author else None,
            url=r.url[:500],
            title=r.title[:300],
            body=r.body,
            published_at=r.created_at,
            ingested_at=now,
            available_at=avail,
            votes=r.score,
            comments=r.num_comments,
            simhash=h,
            sentiment=res.score,
            sentiment_confidence=res.confidence,
            sentiment_model=model.name,
            spam_score=check.score,
            spam_flags=list(check.flags) or None,
        )
        db.add(post)
        await db.flush()
        for lk in links:
            db.add(
                SocialPostLink(
                    post_id=post.id,
                    security_id=lk.security_id,
                    relevance=round(lk.relevance, 3),
                    method=lk.method,
                )
            )
            report.links += 1
            report.affected_security_ids.add(lk.security_id)
        report.new_posts += 1
        report.flagged += check.score >= FLAGGED_AT
        report.fetched[f"r/{source.community}"] += 1
    source.items_total = (source.items_total or 0) + len(todo)
    await db.commit()


async def ingest_social(
    db: AsyncSession,
    provider: SocialProvider | None = None,
    model: SentimentModel | None = None,
) -> SocialReport:
    settings = get_settings()
    report = SocialReport()
    if provider is None:
        from stockscreener.providers.social.reddit import RedditProvider, resolve_mode

        if resolve_mode() == "off":
            report.mode = "off"
            return report
        provider = RedditProvider()
    model = model or get_model(settings.news_sentiment_model)
    report.mode, report.sentiment_model = provider.mode, model.name
    await ensure_default_sources(db, provider.platform)
    linker = SocialLinker(await _candidates(db))
    authors = _Authors(db, provider, settings.social_author_lookups)
    sources = list(
        (
            await db.scalars(
                select(SocialSource).where(
                    SocialSource.enabled.is_(True), SocialSource.platform == provider.platform
                )
            )
        ).all()
    )
    errors: Counter[str] = Counter()
    for src in sources:
        now = datetime.now(UTC)
        try:
            posts = await provider.community_posts(
                src.community, settings.social_posts_per_community
            )
            await store_posts(db, src, posts, linker, model, authors, report, now)
            src.consecutive_failures = 0
            src.last_status = "ok"
        except ProviderError as exc:
            await db.rollback()
            authors.cache.clear()  # rolled-back objects must be reloaded
            errors[f"{provider.platform}_{provider.mode}"] += 1
            refreshed = await db.get(SocialSource, src.id)
            if refreshed is None:
                continue
            src = refreshed
            src.consecutive_failures = (src.consecutive_failures or 0) + 1
            src.last_status = str(exc)[:300]
            report.failures[f"r/{src.community}"] = str(exc)[:200]
            if src.consecutive_failures >= PAUSE_AFTER_FAILURES:
                src.enabled = False
                src.last_status = f"Paused after {PAUSE_AFTER_FAILURES} failures: {exc}"[:300]
        src.last_fetched_at = now
        await db.commit()
    report.author_lookups = authors.done
    await save_usage(
        db, Counter({f"{provider.platform}_{provider.mode}": provider.requests}), errors
    )
    return report


async def securities_with_recent_social(db: AsyncSession, days: int = 10) -> set[int]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = await db.scalars(
        select(SocialPostLink.security_id)
        .join(SocialPost, SocialPost.id == SocialPostLink.post_id)
        .where(SocialPost.available_at >= since)
        .distinct()
    )
    return set(rows.all())
