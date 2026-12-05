"""A source or stock that fails mid-loop must not crash the whole job.

A rollback expires every object in the session, and an async session can't reload an expired
attribute on access (MissingGreenlet). These loops used to read the next item's attributes
after rolling back a failed one, so one refused request from Reddit, Yahoo or a news site
failed the whole run.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import NewsSource, Security, SocialSource
from stockscreener.db.session import rollback_and_reload
from stockscreener.ingestion.fundamentals import FundReport, update_yahoo
from stockscreener.ingestion.news import ingest_news
from stockscreener.ingestion.social import ingest_social
from stockscreener.markets import Market
from stockscreener.news.sentiment import LexiconModel
from stockscreener.providers.base import ProviderError


async def _securities(db: AsyncSession) -> list[Security]:
    db.add_all(
        [
            Security(symbol="AAA", market="US", currency="USD", country="US", name="Aaa"),
            Security(symbol="BBB", market="US", currency="USD", country="US", name="Bbb"),
        ]
    )
    await db.commit()
    return list((await db.scalars(select(Security).order_by(Security.id))).all())


async def test_rollback_and_reload_keeps_objects_readable(db: AsyncSession) -> None:
    secs = await _securities(db)
    secs[0].name = "changed, then rolled back"
    await rollback_and_reload(db, secs)
    assert [s.name for s in secs] == ["Aaa", "Bbb"]


class FailingYahoo:
    """Refuses the first stock; answers the others with nothing."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def earnings(self, symbol: str, market: Market) -> object:
        self.calls.append(symbol)
        if symbol == "AAA":
            raise ProviderError("Yahoo failed: 429 Too Many Requests")
        raise ProviderError("Yahoo failed: no data")  # also a failure, after a rollback

    async def statements(self, symbol: str, market: Market) -> list[object]:
        return []


async def test_yahoo_loop_survives_failures(db: AsyncSession) -> None:
    secs = await _securities(db)
    yahoo = FailingYahoo()
    report = FundReport()
    await update_yahoo(db, yahoo, secs, report)  # type: ignore[arg-type]
    assert yahoo.calls == ["AAA", "BBB"]
    assert len(report.warnings) == 2 and report.warnings[0].startswith("AAA:")


class FailingRss:
    requests = 0

    async def fetch(self, url: str) -> list[object]:
        raise ProviderError("feed failed: 403 Forbidden")


class NoYahooNews:
    async def fetch(self, symbol: str, market: Market) -> list[object]:
        return []


async def test_news_survives_failing_feeds(db: AsyncSession) -> None:
    await _securities(db)
    report = await ingest_news(db, FailingRss(), NoYahooNews(), LexiconModel())  # type: ignore[arg-type]
    sources = (await db.scalars(select(NewsSource).where(NewsSource.kind == "rss"))).all()
    assert sources and all(s.consecutive_failures == 1 for s in sources)
    assert all(s.last_fetched_at is not None for s in sources)
    assert len(report.failures) == len(sources)


class RefusingReddit:
    platform = "reddit"
    mode = "rss"
    requests = 0

    async def community_posts(self, community: str, limit: int) -> list[object]:
        raise ProviderError("Reddit failed: 403 Forbidden")

    async def author_info(self, handle: str) -> None:
        return None


async def test_social_survives_refused_communities(db: AsyncSession) -> None:
    await _securities(db)
    report = await ingest_social(db, RefusingReddit(), LexiconModel())  # type: ignore[arg-type]
    sources = (await db.scalars(select(SocialSource))).all()
    assert sources and all(s.consecutive_failures == 1 for s in sources)
    assert len(report.failures) == len(sources)
