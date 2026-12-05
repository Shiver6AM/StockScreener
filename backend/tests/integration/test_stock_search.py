"""Finding a stock (name or ticker), and fetching everything for one just added."""

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.api.routers.securities import get_search
from stockscreener.db.models import Security, Watchlist, WatchlistItem
from stockscreener.ingestion.universes import apply_membership
from stockscreener.markets import Market
from stockscreener.providers.base import ProviderError, SymbolRef, UniverseEntry
from stockscreener.providers.router import PriceRouter
from stockscreener.providers.search import SearchHit
from stockscreener.workers import jobs

from ..helpers import FakePriceProvider, fixture_bars


class FakeSearch:
    def __init__(self, hits: list[SearchHit], fail: bool = False) -> None:
        self.hits, self.fail = hits, fail

    async def search(self, text: str, limit: int = 10) -> list[SearchHit]:
        if self.fail:
            raise ProviderError("blocked")
        return self.hits[:limit]


HITS = [
    SearchHit("SHOP", Market.US, "Shopify Inc.", "NASDAQ", "stock", "Technology"),
    SearchHit("SHOP", Market.TSX, "Shopify Inc.", "Toronto", "stock", "Technology"),
    SearchHit("SHPD", Market.TSX, "SavvyShort (-2X) Shopify ETF", "Toronto", "ETF"),
]


async def _headers(c: httpx.AsyncClient, db: AsyncSession) -> dict[str, str]:
    await auth.create_user(db, email="me@example.com", display_name="me", password="x" * 12)
    r = await c.post("/auth/login", json={"email": "me@example.com", "password": "x" * 12})
    return {"Authorization": f"Bearer {r.json()['token']}"}


async def test_lookup_merges_online_hits_with_what_the_app_has(db: AsyncSession) -> None:
    await apply_membership(
        db,
        "tsxcomp",
        [UniverseEntry("SHOP", Market.TSX, "Shopify Inc.", "Technology", None, None, None)],
    )
    db.add(Security(symbol="SHOPX", market="US", currency="USD", country="US", name="Shopx"))
    await db.commit()
    app = create_app()
    app.dependency_overrides[get_search] = lambda: FakeSearch(HITS)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        h = await _headers(c, db)
        res = (await c.get("/securities/lookup", params={"q": "shop"}, headers=h)).json()
        assert res["warning"] is None
        rows = [(r["symbol"], r["market"], r["tracked"]) for r in res["results"]]
        assert rows == [
            ("SHOP", "US", False),
            ("SHOP.TO", "TSX", True),  # on the TSX Composite: the daily jobs cover it
            ("SHPD.TO", "TSX", False),
            ("SHOPX", "US", False),  # known to the app, not found online
        ]
        assert res["results"][1]["lists"] == ["S&P/TSX Composite"]
        assert res["results"][2]["kind"] == "ETF"

        app.dependency_overrides[get_search] = lambda: FakeSearch([], fail=True)
        res = (await c.get("/securities/lookup", params={"q": "shop"}, headers=h)).json()
        assert "isn't available" in res["warning"]
        assert [r["symbol"] for r in res["results"]] == ["SHOP.TO", "SHOPX"]


async def test_backfill_fetches_everything_and_survives_a_failing_step(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    ry = SymbolRef("RY", Market.TSX)
    provider = FakePriceProvider({ry: fixture_bars("RY_TO")})
    monkeypatch.setattr(
        jobs, "default_router", lambda: PriceRouter({Market.US: [provider], Market.TSX: [provider]})
    )
    ran: list[str] = []

    async def fundamentals(db: AsyncSession, sec: Security, job: Any) -> None:
        ran.append("fundamentals")
        raise ProviderError("Yahoo is blocking")

    async def news(db: AsyncSession, sec: Security, job: Any) -> None:
        ran.append("news")
        job.details["news_items"] = 3

    async def score(db: AsyncSession, sec: Security, job: Any) -> None:
        ran.append("score")

    monkeypatch.setattr(jobs, "_new_fundamentals", fundamentals)
    monkeypatch.setattr(jobs, "_new_news", news)
    monkeypatch.setattr(jobs, "_new_score", score)
    sec = Security(symbol="RY", market="TSX", currency="CAD", country="CA", name="Royal Bank")
    db.add(sec)
    await db.commit()
    wl = Watchlist(user_id=(await _user(db)), name="mine")
    db.add(wl)
    await db.flush()
    db.add(WatchlistItem(watchlist_id=wl.id, security_id=sec.id))
    await db.commit()

    details = await jobs.backfill_security({}, sec.id)
    assert details["rows_written"] > 500 and details["signals_written"] > 0
    assert ran == ["fundamentals", "news", "score"]
    assert details["news_items"] == 3
    assert any("Yahoo is blocking" in w for w in details["warnings"])


async def _user(db: AsyncSession) -> int:
    u = await auth.create_user(db, email="w@example.com", display_name="w", password="x" * 12)
    return u.id


async def test_backfill_stops_after_prices_when_there_are_none(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakePriceProvider({})
    monkeypatch.setattr(
        jobs, "default_router", lambda: PriceRouter({Market.US: [provider], Market.TSX: [provider]})
    )

    async def boom(*_: object) -> None:
        raise AssertionError("shouldn't run without prices")

    monkeypatch.setattr(jobs, "_new_fundamentals", boom)
    sec = Security(symbol="NOPE", market="US", currency="USD", country="US", name="Nope")
    db.add(sec)
    await db.commit()
    details = await jobs.backfill_security({}, sec.id)
    assert details["rows_written"] == 0
