"""News ingestion: fetch feeds, store new items, de-duplicate, link to stocks, tag events,
score sentiment."""

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    NewsAuthor,
    NewsItem,
    NewsItemLink,
    NewsSource,
    Security,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import Market
from stockscreener.news.dedup import same_story, simhash
from stockscreener.news.events import classify
from stockscreener.news.feeds import RawItem
from stockscreener.news.linking import Candidate, Linker
from stockscreener.news.sentiment import SentimentModel, get_model
from stockscreener.providers.base import ProviderError
from stockscreener.providers.news import RssFetcher, YahooNewsFetcher

log = logging.getLogger(__name__)

PAUSE_AFTER_FAILURES = 20
DUP_WINDOW = timedelta(days=3)
YAHOO_SOURCE = "Yahoo Finance (per stock)"

# (name, url, category, region). Verified on the server's status page; admins can disable or
# add feeds in the Sources page.
DEFAULT_SOURCES: list[tuple[str, str, str, str]] = [
    (
        "MarketWatch: Top stories",
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "news",
        "US",
    ),
    (
        "MarketWatch: Market pulse",
        "https://feeds.content.dowjones.io/public/rss/mw_marketpulse",
        "news",
        "US",
    ),
    (
        "CNBC: Top news",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        "news",
        "US",
    ),
    (
        "CNBC: Earnings",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839135",
        "news",
        "US",
    ),
    (
        "Seeking Alpha: Market currents",
        "https://seekingalpha.com/market_currents.xml",
        "analysis",
        "US",
    ),
    ("Nasdaq: Markets", "https://www.nasdaq.com/feed/rssoutbound?category=Markets", "news", "US"),
    (
        "Globe and Mail: Business",
        "https://www.theglobeandmail.com/arc/outboundfeeds/rss/category/business/",
        "news",
        "CA",
    ),
    ("Financial Post", "https://financialpost.com/feed", "news", "CA"),
    ("CBC: Business", "https://www.cbc.ca/webfeed/rss/rss-business", "news", "CA"),
    (
        "PR Newswire: Financial services",
        "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss",
        "press",
        "US",
    ),
]


@dataclass
class NewsReport:
    fetched: Counter[str] = field(default_factory=Counter)
    new_items: int = 0
    duplicates: int = 0
    links: int = 0
    failures: dict[str, str] = field(default_factory=dict)
    sentiment_model: str = ""
    affected_security_ids: set[int] = field(default_factory=set)


async def ensure_default_sources(db: AsyncSession) -> int:
    existing = set((await db.scalars(select(NewsSource.name))).all())
    added = 0
    if YAHOO_SOURCE not in existing:
        db.add(
            NewsSource(
                kind="yahoo_ticker",
                name=YAHOO_SOURCE,
                url=None,
                category="news",
                region="GLOBAL",
                weight=1.0,
                enabled=True,
            )
        )
        added += 1
    if not existing:  # only seed RSS defaults on a fresh install (admins may delete them)
        for name, url, category, region in DEFAULT_SOURCES:
            db.add(NewsSource(kind="rss", name=name, url=url, category=category, region=region))
            added += 1
    await db.commit()
    return added


async def _candidates(db: AsyncSession) -> list[Candidate]:
    rows = (
        await db.execute(
            select(Security.id, Security.symbol, Security.market, Security.name).where(
                Security.is_active.is_(True)
            )
        )
    ).all()
    return [Candidate(r.id, r.symbol, Market(r.market), r.name) for r in rows]


async def _watchlist_securities(db: AsyncSession) -> list[Security]:
    ids = select(WatchlistItem.security_id).join(
        Watchlist, Watchlist.id == WatchlistItem.watchlist_id
    )
    return list((await db.scalars(select(Security).where(Security.id.in_(ids)))).all())


async def _author(
    db: AsyncSession, source_id: int, name: str | None, cache: dict[tuple[int, str], int]
) -> int | None:
    if not name:
        return None
    name = name.strip()[:200]
    key = (source_id, name)
    if key in cache:
        return cache[key]
    a = await db.scalar(
        select(NewsAuthor).where(NewsAuthor.source_id == source_id, NewsAuthor.name == name)
    )
    if a is None:
        a = NewsAuthor(source_id=source_id, name=name)
        db.add(a)
        await db.flush()
    cache[key] = a.id
    return a.id


def available_time(published: datetime | None, ingested: datetime) -> datetime:
    """Publication time, but never in the future of when we actually saw it."""
    if published is None or published > ingested + timedelta(minutes=5):
        return ingested
    return published


async def store_items(
    db: AsyncSession,
    source: NewsSource,
    raw: list[RawItem],
    linker: Linker,
    model: SentimentModel,
    report: NewsReport,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    if not raw:
        return
    urls = [r.url[:1000] for r in raw]
    known = set((await db.scalars(select(NewsItem.url).where(NewsItem.url.in_(urls)))).all())
    fresh = []
    seen: set[str] = set()
    for r in raw:
        u = r.url[:1000]
        if u in known or u in seen:
            continue
        seen.add(u)
        fresh.append(r)
    if not fresh:
        return
    recent = (
        await db.execute(
            select(
                NewsItem.id,
                NewsItem.simhash,
                NewsItem.sentiment,
                NewsItem.sentiment_confidence,
                NewsItem.title,
            ).where(NewsItem.available_at >= now - DUP_WINDOW, NewsItem.dup_of.is_(None))
        )
    ).all()
    pool = [(r.id, r.simhash, r.sentiment, r.sentiment_confidence, r.title) for r in recent]
    authors: dict[tuple[int, str], int] = {}
    new_rows: list[tuple[NewsItem, RawItem]] = []
    for r in fresh:
        h = simhash(r.title)
        dup = next((p for p in pool if same_story(p[4], p[1], r.title, h)), None)
        item = NewsItem(
            source_id=source.id,
            author_id=await _author(db, source.id, r.author, authors),
            url=r.url[:1000],
            title=r.title[:500],
            summary=r.summary,
            published_at=r.published_at,
            ingested_at=now,
            available_at=available_time(r.published_at, now),
            simhash=h,
            dup_of=dup[0] if dup else None,
            sentiment=dup[2] if dup else None,
            sentiment_confidence=dup[3] if dup else None,
            event_types=classify(r.title, r.summary) or None,
        )
        db.add(item)
        new_rows.append((item, r))
        if dup:
            report.duplicates += 1
    await db.flush()
    # Duplicates within the same fetch (the check above only looked at stored items):
    batch: list[tuple[int, int, str]] = []
    for item, _r in new_rows:
        if item.dup_of is None:
            twin = next(
                (bid for bid, bh, bt in batch if same_story(bt, bh, item.title, item.simhash)),
                None,
            )
            if twin is not None:
                item.dup_of = twin
                report.duplicates += 1
            else:
                batch.append((item.id, item.simhash, item.title))
    to_score = [(item, r) for item, r in new_rows if item.dup_of is None]
    results = model.score([f"{r.title}. {r.summary or ''}"[:512] for _, r in to_score])
    for (item, _r), res in zip(to_score, results, strict=True):
        item.sentiment, item.sentiment_confidence = res.score, res.confidence
        item.sentiment_model = model.name
    by_id = {item.id: item for item, _ in new_rows}
    for item, r in new_rows:
        if item.dup_of in by_id:  # in-batch duplicate copies its twin's sentiment
            original = by_id[item.dup_of]
            item.sentiment = original.sentiment
            item.sentiment_confidence = original.sentiment_confidence
        for link in linker.link(r.title, r.summary, r.tickers):
            db.add(
                NewsItemLink(
                    item_id=item.id,
                    security_id=link.security_id,
                    relevance=round(link.relevance, 3),
                    method=link.method,
                )
            )
            report.links += 1
            report.affected_security_ids.add(link.security_id)
    source.items_total = (source.items_total or 0) + len(new_rows)
    report.new_items += len(new_rows)
    report.fetched[source.name] += len(new_rows)
    await db.commit()


async def ingest_news(
    db: AsyncSession,
    rss: RssFetcher | None = None,
    yahoo: YahooNewsFetcher | None = None,
    model: SentimentModel | None = None,
) -> NewsReport:
    rss = rss or RssFetcher()
    yahoo = yahoo or YahooNewsFetcher()
    model = model or get_model(get_settings().news_sentiment_model)
    report = NewsReport(sentiment_model=model.name)
    await ensure_default_sources(db)
    linker = Linker(await _candidates(db))
    sources = list((await db.scalars(select(NewsSource).where(NewsSource.enabled.is_(True)))).all())
    for src in sources:
        now = datetime.now(UTC)
        try:
            if src.kind == "rss" and src.url:
                items = await rss.fetch(src.url)
                await store_items(db, src, items, linker, model, report)
            elif src.kind == "yahoo_ticker":
                for sec in (await _watchlist_securities(db))[
                    : get_settings().news_yahoo_max_tickers
                ]:
                    try:
                        items = await yahoo.fetch(sec.symbol, Market(sec.market))
                    except ProviderError as exc:
                        report.failures[f"{src.name} {sec.symbol}"] = str(exc)[:200]
                        continue
                    await store_items(db, src, items, linker, model, report)
            src.consecutive_failures = 0
            src.last_status = "ok"
        except ProviderError as exc:
            await db.rollback()
            refreshed = await db.get(NewsSource, src.id)
            if refreshed is None:
                continue
            src = refreshed
            src.consecutive_failures = (src.consecutive_failures or 0) + 1
            src.last_status = str(exc)[:300]
            report.failures[src.name] = str(exc)[:200]
            if src.consecutive_failures >= PAUSE_AFTER_FAILURES:
                src.enabled = False
                src.last_status = f"Paused after {PAUSE_AFTER_FAILURES} failures: {exc}"[:300]
        src.last_fetched_at = now
        await db.commit()
    return report


async def ingest_security_news(
    db: AsyncSession,
    sec: Security,
    yahoo: YahooNewsFetcher | None = None,
    model: SentimentModel | None = None,
) -> NewsReport:
    """Recent Yahoo news for one stock (e.g. just added), if the per-stock source is on."""
    yahoo = yahoo or YahooNewsFetcher()
    model = model or get_model(get_settings().news_sentiment_model)
    report = NewsReport(sentiment_model=model.name)
    await ensure_default_sources(db)
    src = await db.scalar(
        select(NewsSource).where(NewsSource.kind == "yahoo_ticker", NewsSource.enabled.is_(True))
    )
    if src is None:
        return report
    items = await yahoo.fetch(sec.symbol, Market(sec.market))
    await store_items(db, src, items, Linker(await _candidates(db)), model, report)
    await db.commit()
    return report


async def securities_with_recent_news(db: AsyncSession, days: int = 15) -> set[int]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = await db.scalars(
        select(NewsItemLink.security_id)
        .join(NewsItem, NewsItem.id == NewsItemLink.item_id)
        .where(NewsItem.available_at >= since)
        .distinct()
    )
    return set(rows.all())
