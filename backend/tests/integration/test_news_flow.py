"""News ingestion, signals and API against a real database (fake fetchers)."""

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.db.models import (
    NewsItem,
    NewsItemLink,
    NewsSource,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.ingestion.news import ingest_news, securities_with_recent_news
from stockscreener.ingestion.news_signals import compute_news_signals
from stockscreener.ingestion.universes import apply_membership
from stockscreener.markets import Market
from stockscreener.news.feeds import RawItem, parse_feed
from stockscreener.news.sentiment import LexiconModel
from stockscreener.providers.base import ProviderError, UniverseEntry

from ..helpers import FIXTURES


class FakeRss:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch(self, url: str) -> list[RawItem]:
        self.calls.append(url)
        if "marketwatch" in url or "dowjones" in url:
            return parse_feed((FIXTURES / "news_rss.xml").read_bytes())
        if "cnbc" in url:
            return parse_feed((FIXTURES / "news_atom.xml").read_bytes())
        raise ProviderError("HTTP 404")


class FakeYahoo:
    async def fetch(self, symbol: str, market: Market) -> list[RawItem]:
        return [
            RawItem(
                "https://y.example.com/" + symbol,
                f"{symbol} shares jump on record growth",
                None,
                datetime(2026, 11, 30, 18, 0, tzinfo=UTC),
                "Wire",
                (symbol,),
            )
        ]


def _e(sym: str, m: Market, name: str) -> UniverseEntry:
    return UniverseEntry(sym, m, name, None, None, None, None)


async def _setup(db: AsyncSession) -> None:
    await apply_membership(
        db, "sp500", [_e("AAPL", Market.US, "Apple Inc."), _e("NVDA", Market.US, "Nvidia")]
    )
    await apply_membership(
        db,
        "tsx60",
        [_e("RY", Market.TSX, "Royal Bank of Canada"), _e("SHOP", Market.TSX, "Shopify Inc.")],
    )


async def test_ingest_links_dedups_and_scores(db: AsyncSession) -> None:
    await _setup(db)
    rss = FakeRss()
    report = await ingest_news(db, rss=rss, yahoo=FakeYahoo(), model=LexiconModel())  # type: ignore[arg-type]
    # 4 RSS items + 1 Atom item (other feeds 404 or repeat them; no watchlists -> no Yahoo)
    assert report.new_items == 5 and report.duplicates == 1
    sources = {s.name: s for s in (await db.scalars(select(NewsSource))).all()}
    assert len(sources) == 11  # 10 default feeds + Yahoo per-stock
    failing = [s for s in sources.values() if s.consecutive_failures]
    assert failing and all("404" in (s.last_status or "") for s in failing)

    items = {i.url: i for i in (await db.scalars(select(NewsItem))).all()}
    copy = items["https://syndicate.example.com/apple-beats-copy"]
    original = items["https://news.example.com/apple-beats"]
    assert copy.dup_of == original.id and copy.sentiment == original.sentiment
    assert original.sentiment is not None and original.sentiment > 0
    assert original.event_types == ["earnings_beat"]

    # Re-running stores nothing new
    again = await ingest_news(db, rss=rss, yahoo=FakeYahoo(), model=LexiconModel())  # type: ignore[arg-type]
    assert again.new_items == 0

    aapl = await db.scalar(select(Security).where(Security.symbol == "AAPL"))
    assert aapl is not None
    links = (
        await db.scalars(select(NewsItemLink).where(NewsItemLink.security_id == aapl.id))
    ).all()
    assert {lk.method for lk in links} >= {"exchange"}

    ids = await securities_with_recent_news(db, days=10_000)
    written = await compute_news_signals(db, ids, now=datetime(2026, 12, 1, 23, tzinfo=UTC))
    assert written > 0
    sig = await db.scalar(
        select(Signal).where(
            Signal.security_id == aapl.id,
            Signal.signal_type == "news.sentiment_3d",
            Signal.date == date(2026, 12, 1),
        )
    )
    assert sig is not None and sig.score > 0
    beat = await db.scalar(select(Signal).where(Signal.signal_type == "event.news_earnings_beat"))
    assert beat is not None and beat.security_id == aapl.id
    # published 21:05 UTC Nov 30, after the 21:00 close -> counts for the next session
    assert beat.date == date(2026, 12, 1)


async def _login(c: httpx.AsyncClient, db: AsyncSession, email: str, admin: bool) -> dict[str, str]:
    await auth.create_user(db, email=email, display_name=email, password="x" * 12, is_admin=admin)
    t = (await c.post("/auth/login", json={"email": email, "password": "x" * 12})).json()["token"]
    return {"Authorization": f"Bearer {t}"}


async def test_news_api_and_source_admin(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    await _setup(db)
    await ingest_news(db, rss=FakeRss(), yahoo=FakeYahoo(), model=LexiconModel())  # type: ignore[arg-type]

    async def fake_fetch(self: Any, url: str) -> list[RawItem]:
        if "bad" in url:
            raise ProviderError("Not a valid RSS/Atom feed")
        return parse_feed((FIXTURES / "news_atom.xml").read_bytes())

    monkeypatch.setattr("stockscreener.providers.news.RssFetcher.fetch", fake_fetch)
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        admin = await _login(c, db, "admin@example.com", True)
        user = await _login(c, db, "user@example.com", False)
        uid = await db.scalar(select(auth.User.id).where(auth.User.email == "user@example.com"))  # type: ignore[attr-defined]
        ry = await db.scalar(select(Security).where(Security.symbol == "RY"))
        wl = Watchlist(user_id=uid, name="Mine")
        db.add(wl)
        await db.flush()
        db.add(WatchlistItem(watchlist_id=wl.id, security_id=ry.id))  # type: ignore[union-attr]
        await db.commit()

        mine = (await c.get("/news", headers=user, params={"days": 90})).json()
        assert mine and all("RY.TO" in i["symbols"] for i in mine)
        everything = (
            await c.get("/news", headers=user, params={"scope": "all", "days": 90})
        ).json()
        assert len(everything) > len(mine)
        assert not any(i["duplicate"] for i in everything)  # duplicates hidden

        stock = (await c.get("/securities/AAPL/news", headers=user, params={"days": 90})).json()
        assert stock["items"][0]["events"] == ["Earnings beat"]

        srcs = (await c.get("/news/sources", headers=user)).json()
        assert len(srcs) == 11
        sid = srcs[0]["id"]
        # only admins can change sources
        assert (
            await c.patch(f"/news/sources/{sid}", headers=user, json={"enabled": False})
        ).status_code == 403
        r = await c.patch(
            f"/news/sources/{sid}", headers=admin, json={"enabled": False, "weight": 0.5}
        )
        assert r.status_code == 200 and r.json()["enabled"] is False
        new = {"name": "My feed", "url": "https://feeds.example.com/good.xml"}
        assert (await c.post("/news/sources", headers=user, json=new)).status_code == 403
        assert (await c.post("/news/sources", headers=admin, json=new)).status_code == 201
        bad = {"name": "Bad feed", "url": "https://bad.example.com/x"}
        assert (await c.post("/news/sources", headers=admin, json=bad)).status_code == 422
        assert (await db.scalar(select(func.count()).select_from(NewsSource))) == 12

        authors = (await c.get(f"/news/sources/{sid}/authors", headers=user)).json()
        if authors:
            aid = authors[0]["id"]
            assert (
                await c.patch(f"/news/authors/{aid}", headers=admin, json={"muted": True})
            ).json()["muted"]
