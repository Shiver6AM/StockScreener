"""SEC + Yahoo fundamentals end to end against a real database (fake network clients)."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.db.models import (
    EarningsEvent,
    FundamentalFact,
    InsiderTransaction,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.fundamentals.facts import Fact
from stockscreener.ingestion.fundamental_signals import compute_fundamental_signals
from stockscreener.ingestion.fundamentals import (
    FundReport,
    sync_cik_map,
    update_earnings,
    update_sec,
    update_yahoo_statements,
)
from stockscreener.ingestion.prices import ingest_prices
from stockscreener.ingestion.universes import apply_membership
from stockscreener.markets import Market
from stockscreener.providers.base import SymbolRef, UniverseEntry
from stockscreener.providers.router import PriceRouter
from stockscreener.providers.sec import Filing, form4_xml_document, parse_tickers
from stockscreener.providers.yahoo_fundamentals import EarningsInfo, estimated_available
from stockscreener.securities import tracked_securities

from ..helpers import FIXTURES, FakePriceProvider, synthetic_bars

NOW = datetime(2025, 11, 28, 23, 0, tzinfo=UTC)
UPCOMING = datetime.now(UTC).date() + timedelta(days=20)  # relative to the real today


class FakeSec:
    name = "sec"
    configured = True

    def __init__(self) -> None:
        self.requests = 0
        self.errors = 0
        self.facts_calls = 0

    async def companies(self):  # type: ignore[no-untyped-def]
        return parse_tickers(
            json.loads((FIXTURES / "sec_company_tickers_exchange.json").read_text())
        )

    async def submissions(self, cik: str) -> dict[str, Any] | None:
        self.requests += 1
        if cik.lstrip("0") != "999999":
            return None
        return json.loads((FIXTURES / "sec_submissions_acme.json").read_text())

    async def company_facts(self, cik: str) -> dict[str, Any] | None:
        self.facts_calls += 1
        return json.loads((FIXTURES / "sec_companyfacts_acme.json").read_text())

    async def form4(self, cik: str, filing: Filing) -> str | None:
        doc = form4_xml_document(filing.primary_document or "")
        name = doc.replace("form4-", "sec_form4_").replace("-", "_")
        path = FIXTURES / name
        return path.read_text() if path.exists() else None


class FakeYahoo:
    name = "yahoo"
    requests = 0
    errors = 0

    async def earnings(self, symbol: str, market: Market) -> EarningsInfo:
        return EarningsInfo(
            upcoming_date=UPCOMING,
            eps_estimate=1.9,
            revenue_estimate=160e6,
            history=[(date(2025, 9, 30), 3.0, 2.8, 7.14), (date(2025, 6, 30), 2.8, 2.9, -3.45)],
        )

    async def statements(self, symbol: str, market: Market) -> list[Fact]:
        end = date(2025, 7, 31)
        return [
            Fact(
                "revenue",
                "Q",
                None,
                end - timedelta(days=91 * i),
                1000.0 + i,
                "CAD",
                None,
                None,
                estimated_available(end - timedelta(days=91 * i), False),
            )
            for i in range(5)
        ]


def _entry(sym: str, market: Market, name: str) -> UniverseEntry:
    return UniverseEntry(sym, market, name, "Industrials", None, None, None)


async def _setup(db: AsyncSession) -> list[Security]:
    await apply_membership(db, "sp500", [_entry("ACME", Market.US, "Acme Corp")])
    await apply_membership(db, "tsx60", [_entry("ATD", Market.TSX, "Alimentation Couche-Tard")])
    secs = await tracked_securities(db)
    prices = {
        SymbolRef("ACME", Market.US): synthetic_bars(
            Market.US, date(2023, 1, 3), date(2025, 11, 28)
        ),
        SymbolRef("ATD", Market.TSX): synthetic_bars(
            Market.TSX, date(2023, 1, 3), date(2025, 11, 28)
        ),
    }
    p = FakePriceProvider(prices)
    await ingest_prices(db, PriceRouter({Market.US: [p], Market.TSX: [p]}), secs, now=NOW)
    return secs


async def test_sec_and_yahoo_pipeline(db: AsyncSession) -> None:
    secs = await _setup(db)
    sec_client = FakeSec()
    mapping = await sync_cik_map(db, sec_client, secs)  # type: ignore[arg-type]
    assert mapping == {"sec": 1, "yahoo": 1}
    acme = next(s for s in secs if s.symbol == "ACME")
    atd = next(s for s in secs if s.symbol == "ATD")
    assert acme.cik == "0000999999" and acme.fundamentals_source == "sec"
    assert atd.fundamentals_source == "yahoo"

    report = await update_sec(db, sec_client, secs, NOW)  # type: ignore[arg-type]
    assert report.companies == 1 and report.facts_updated == ["ACME"]
    assert report.earnings_releases == 2  # two 8-Ks with item 2.02 (not the 5.07 one)
    assert await db.scalar(select(func.count()).select_from(FundamentalFact)) > 50
    # Form 4: two buys + one sale; the filing where Acme is the *buyer* of another issuer is skipped
    trades = (
        await db.scalars(select(InsiderTransaction).order_by(InsiderTransaction.transaction_date))
    ).all()
    assert [(t.insider_name, t.code) for t in trades] == [
        ("Doe Jane", "P"),
        ("Smith John", "P"),
        ("Roe Richard", "S"),
    ]

    # Running again: nothing new -> no facts download, no duplicate trades
    report2 = await update_sec(db, sec_client, secs, NOW)  # type: ignore[arg-type]
    assert sec_client.facts_calls == 1 and report2.insider_rows == 0

    yahoo = FakeYahoo()
    rep = FundReport()
    for s in secs:
        await update_earnings(db, yahoo, s, rep, today=date(2025, 11, 28))  # type: ignore[arg-type]
    await update_yahoo_statements(db, yahoo, atd, rep)  # type: ignore[arg-type]
    events = (
        await db.scalars(
            select(EarningsEvent)
            .where(EarningsEvent.security_id == acme.id)
            .order_by(EarningsEvent.event_date)
        )
    ).all()
    # Yahoo's EPS surprises attach to the SEC-timestamped releases
    nov = next(e for e in events if e.event_date == date(2025, 11, 3))
    assert nov.period_end == date(2025, 9, 30) and nov.surprise_pct == pytest.approx(7.14)
    assert nov.announced_at == datetime(2025, 11, 3, 21, 1, tzinfo=UTC)
    assert any(e.status == "upcoming" and e.event_date == UPCOMING for e in events)
    atd_events = (
        await db.scalars(select(EarningsEvent).where(EarningsEvent.security_id == atd.id))
    ).all()
    assert {e.source for e in atd_events if e.status == "reported"} == {"yahoo_est"}

    written = await compute_fundamental_signals(db, secs, {acme.id, atd.id})
    assert written > 0
    types = set(
        (
            await db.scalars(
                select(Signal.signal_type).where(Signal.security_id == acme.id).distinct()
            )
        ).all()
    )
    assert {
        "fundamental.revenue_growth",
        "insider.net_buying_90d",
        "event.earnings_surprise",
        "event.insider_cluster_buy",
    } <= types
    cluster = await db.scalar(
        select(Signal).where(Signal.signal_type == "event.insider_cluster_buy")
    )
    assert cluster is not None and cluster.date == date(2025, 10, 24)
    assert cluster.available_at == datetime(
        2025, 10, 28, 21, 10, tzinfo=UTC
    )  # 2nd buy's filing (EDT)


async def test_fundamentals_api(db: AsyncSession) -> None:
    secs = await _setup(db)
    sec_client, yahoo = FakeSec(), FakeYahoo()
    await sync_cik_map(db, sec_client, secs)  # type: ignore[arg-type]
    await update_sec(db, sec_client, secs, NOW)  # type: ignore[arg-type]
    rep = FundReport()
    for s in secs:
        await update_earnings(db, yahoo, s, rep, today=date(2025, 11, 28))  # type: ignore[arg-type]
    await compute_fundamental_signals(db, secs, {s.id for s in secs})

    user = await auth.create_user(db, email="me@example.com", display_name="Me", password="x" * 12)
    acme = next(s for s in secs if s.symbol == "ACME")
    wl = Watchlist(user_id=user.id, name="Mine")
    db.add(wl)
    await db.flush()
    db.add(WatchlistItem(watchlist_id=wl.id, security_id=acme.id))
    await db.commit()

    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        token = (
            await c.post("/auth/login", json={"email": "me@example.com", "password": "x" * 12})
        ).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        f = (await c.get("/securities/ACME/fundamentals", headers=h)).json()
        assert f["status"] == "ok" and f["source"] == "sec" and f["latest_period"] == "2025-09-30"
        metrics = {m["key"]: m["value"] for m in f["metrics"]}
        assert metrics["revenue_ttm"] == pytest.approx(545e6)
        assert {v["key"] for v in f["valuation"]} >= {"pe", "market_cap"}
        assert f["quarterly"][0]["period_end"] == "2025-09-30"
        assert f["quarterly"][0]["revenue"] == pytest.approx(150e6)

        ins = (await c.get("/securities/ACME/insiders", headers=h, params={"days": 730})).json()
        assert ins["available"] and len(ins["transactions"]) == 3

        earn = (await c.get("/securities/ACME/earnings", headers=h)).json()
        assert earn["upcoming"]["date"] == UPCOMING.isoformat()
        assert any(e["surprise_pct"] for e in earn["history"])

        atd = (await c.get("/securities/ATD.TO/insiders", headers=h)).json()
        assert not atd["available"] and "SEDI" in atd["note"]

        up = (await c.get("/earnings/upcoming", headers=h, params={"days": 90})).json()
        assert [u["symbol"] for u in up] == ["ACME"]  # ATD isn't on this user's watchlist
