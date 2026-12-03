"""Ingestion, signals and the market-data API against a real database (fake providers)."""

from datetime import UTC, date, datetime

import httpx
import polars as pl
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api import queue
from stockscreener.api.main import create_app
from stockscreener.api.routers.watchlists import get_price_router
from stockscreener.db.models import FxRate, PriceBar, Security, Signal, UniverseMember
from stockscreener.ingestion.fx import ingest_fx, usd_cad_on
from stockscreener.ingestion.prices import ingest_prices
from stockscreener.ingestion.signals import compute_signals
from stockscreener.ingestion.universes import apply_membership, ensure_benchmarks
from stockscreener.markets import Market, session_close_utc
from stockscreener.providers.base import SymbolRef, UniverseEntry
from stockscreener.providers.router import PriceRouter
from stockscreener.securities import tracked_securities

from ..helpers import FakePriceProvider, fixture_bars, synthetic_bars

NOW = datetime(2021, 12, 31, 23, 0, tzinfo=UTC)  # after the close on Dec 31, 2021
AAPL, SPY, RY = (
    SymbolRef("AAPL", Market.US),
    SymbolRef("SPY", Market.US),
    SymbolRef("RY", Market.TSX),
)


def _entry(symbol: str, market: Market = Market.US) -> UniverseEntry:
    return UniverseEntry(symbol, market, f"{symbol} Corp", "Tech", None, None, date(2000, 1, 1))


@pytest.fixture
def provider() -> FakePriceProvider:
    return FakePriceProvider(
        {AAPL: fixture_bars("AAPL"), SPY: fixture_bars("SPY"), RY: fixture_bars("RY_TO")}
    )


def _router(p: FakePriceProvider) -> PriceRouter:
    return PriceRouter({Market.US: [p], Market.TSX: [p]})


async def test_membership_sync_keeps_history(db: AsyncSession) -> None:
    r1 = await apply_membership(db, "sp500", [_entry("AAA"), _entry("BBB")], date(2026, 1, 5))
    assert (r1.added, r1.removed) == (2, 0)
    r2 = await apply_membership(db, "sp500", [_entry("BBB"), _entry("CCC")], date(2026, 2, 2))
    assert (r2.added, r2.removed) == (1, 1)
    members = (await db.scalars(select(UniverseMember))).all()
    assert len(members) == 3  # AAA closed, not deleted
    closed = [m for m in members if m.valid_to is not None]
    assert [m.valid_to for m in closed] == [date(2026, 2, 2)]
    # First sync used the published "date added"; later additions use the sync date.
    assert sorted(m.valid_from for m in members) == [date(2000, 1, 1)] * 2 + [date(2026, 2, 2)]


async def test_ingest_backfill_then_incremental(
    db: AsyncSession, provider: FakePriceProvider
) -> None:
    await apply_membership(db, "sp500", [_entry("AAPL")])
    await ensure_benchmarks(db)
    secs = await tracked_securities(db)
    assert {s.symbol for s in secs} == {"AAPL", "SPY", "XIU"}

    # Serve only data up to mid-December first
    full = dict(provider.data)
    provider.data = {k: v.filter(pl.col("date") <= date(2021, 12, 15)) for k, v in full.items()}
    report = await ingest_prices(db, _router(provider), secs, now=NOW)
    assert "XIU" in " ".join(report.missing)  # no fake data for XIU
    n1 = await db.scalar(select(func.count()).select_from(PriceBar))
    assert n1 and n1 > 1000

    provider.data = full
    provider.calls.clear()
    report2 = await ingest_prices(db, _router(provider), secs, now=NOW)
    assert report2.full_refetches == []
    # incremental request started a week before the last stored date
    _, start, end = provider.calls[0]
    assert start == date(2021, 12, 8) and end == date(2021, 12, 31)
    aapl = await db.scalar(select(Security).where(Security.symbol == "AAPL"))
    assert aapl is not None
    last = await db.scalar(select(func.max(PriceBar.date)).where(PriceBar.security_id == aapl.id))
    assert last == date(2021, 12, 30)


async def test_split_triggers_full_refetch(db: AsyncSession) -> None:
    ref = SymbolRef("SPLT", Market.US)
    old = synthetic_bars(Market.US, date(2021, 1, 4), date(2021, 12, 31))
    p = FakePriceProvider({ref: old.filter(pl.col("date") <= date(2021, 12, 15))})
    await apply_membership(db, "sp500", [_entry("SPLT")])
    secs = await tracked_securities(db)
    await ingest_prices(db, _router(p), secs, now=NOW)
    # The provider now reports a 2:1 split on Dec 20: all history is re-adjusted.
    split_day = date(2021, 12, 20)
    adjusted = old.with_columns(
        pl.when(pl.col("date") < split_day).then(pl.col("close") / 2).otherwise(pl.col("close")),
        pl.when(pl.col("date") == split_day).then(2.0).otherwise(1.0).alias("split_ratio"),
    )
    p.data = {ref: adjusted}
    report = await ingest_prices(db, _router(p), secs, now=NOW)
    assert report.full_refetches == ["SPLT"]
    first = await db.scalar(select(PriceBar.close).order_by(PriceBar.date).limit(1))
    assert first == pytest.approx(adjusted.get_column("close")[0])


async def test_raising_history_years_refetches_once(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After PRICE_HISTORY_YEARS goes up, existing securities get their longer history once."""
    from stockscreener.config import get_settings

    ref = SymbolRef("LONG", Market.US)
    young = SymbolRef("YNG", Market.US)  # listed recently: nothing older exists
    p = FakePriceProvider(
        {
            ref: synthetic_bars(Market.US, date(2015, 1, 2), date(2021, 12, 31)),
            young: synthetic_bars(Market.US, date(2020, 6, 1), date(2021, 12, 31)),
        }
    )
    await apply_membership(db, "sp500", [_entry("LONG"), _entry("YNG")])
    secs = await tracked_securities(db)
    monkeypatch.setenv("PRICE_HISTORY_YEARS", "2")
    get_settings.cache_clear()
    try:
        await ingest_prices(db, _router(p), secs, now=NOW)
        first = await db.scalar(select(func.min(PriceBar.date)))
        assert first is not None and first >= date(2019, 12, 1)

        monkeypatch.setenv("PRICE_HISTORY_YEARS", "5")
        get_settings.cache_clear()
        report = await ingest_prices(db, _router(p), secs, now=NOW)
        assert sorted(report.history_extended) == ["LONG", "YNG"]
        assert len(report.refetched_ids) == 2  # signals get recomputed in full
        long_sec = await db.scalar(select(Security).where(Security.symbol == "LONG"))
        assert long_sec is not None
        first = await db.scalar(
            select(func.min(PriceBar.date)).where(PriceBar.security_id == long_sec.id)
        )
        assert first is not None and first <= date(2017, 1, 10)

        p.calls.clear()
        report = await ingest_prices(db, _router(p), secs, now=NOW)
        assert report.history_extended == [] and report.refetched_ids == set()
        assert all(start >= date(2021, 12, 1) for _, start, _ in p.calls)  # incremental
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_signals_stored_point_in_time(db: AsyncSession, provider: FakePriceProvider) -> None:
    await apply_membership(db, "sp500", [_entry("AAPL")])
    await ensure_benchmarks(db)
    secs = await tracked_securities(db)
    await ingest_prices(db, _router(provider), secs, now=NOW)
    written = await compute_signals(db, secs)
    assert written > 100
    row = await db.scalar(select(Signal).where(Signal.signal_type == "momentum.rsi14").limit(1))
    assert row is not None
    # available at that session's 16:00 New York close
    assert row.available_at == session_close_utc(Market.US, row.date)
    assert -1 <= row.score <= 1


async def test_fx_ingest_and_lookup(db: AsyncSession) -> None:
    class FakeFx:
        name = "fakefx"

        noon_calls = 0

        async def usd_cad(self, start: date, end: date) -> pl.DataFrame:
            return pl.DataFrame(
                {"date": [date(2026, 11, 27), date(2026, 11, 30)], "rate": [1.40, 1.41]}
            )

        async def usd_cad_noon(self, start: date, end: date) -> pl.DataFrame:
            self.noon_calls += 1
            assert end < date(2017, 1, 3)
            # overlaps the main series on its first day: the main series must win
            return pl.DataFrame(
                {"date": [date(2007, 5, 1), date(2016, 12, 30)], "rate": [1.1089, 1.3427]}
            )

    fx = FakeFx()
    assert await ingest_fx(db, fx, today=date(2026, 12, 1)) == 4  # + legacy noon rates
    assert await ingest_fx(db, fx, today=date(2026, 12, 1)) == 2  # upsert; noon loaded once
    assert fx.noon_calls == 1
    assert await db.scalar(select(func.count()).select_from(FxRate)) == 4
    assert await usd_cad_on(db, date(2026, 11, 29)) == 1.40  # weekend -> Friday's rate
    assert await usd_cad_on(db, date(2026, 11, 1)) == 1.3427  # last rate before (2016)
    assert await usd_cad_on(db, date(2007, 4, 30)) is None
    noon = await db.scalar(select(FxRate.source).where(FxRate.date == date(2007, 5, 1)))
    assert noon == "fakefx_noon"


async def _login(client: httpx.AsyncClient, db: AsyncSession, email: str) -> dict[str, str]:
    await auth.create_user(db, email=email, display_name=email, password="x" * 12)
    r = await client.post("/auth/login", json={"email": email, "password": "x" * 12})
    return {"Authorization": f"Bearer {r.json()['token']}"}


async def test_watchlist_api_flow(
    db: AsyncSession, provider: FakePriceProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    enqueued: list[tuple[str, tuple[object, ...]]] = []

    async def fake_enqueue(job: str, *args: object, job_id: str | None = None) -> bool:
        enqueued.append((job, args))
        return True

    monkeypatch.setattr("stockscreener.api.routers.watchlists.enqueue", fake_enqueue)
    app = create_app()
    app.dependency_overrides[get_price_router] = lambda: _router(provider)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        me = await _login(c, db, "me@example.com")
        other = await _login(c, db, "other@example.com")

        lists = (await c.get("/watchlists", headers=me)).json()
        assert [w["name"] for w in lists] == ["My watchlist"]
        wl = lists[0]["id"]

        r = await c.post(f"/watchlists/{wl}/items", json={"symbol": "aapl"}, headers=me)
        assert r.status_code == 201, r.text
        assert r.json()["status"] == "loading"
        assert enqueued and enqueued[0][0] == "backfill_security"

        assert (
            await c.post(f"/watchlists/{wl}/items", json={"symbol": "AAPL"}, headers=me)
        ).status_code == 409
        assert (
            await c.post(f"/watchlists/{wl}/items", json={"symbol": "NOPE"}, headers=me)
        ).status_code == 404
        assert (
            await c.post(f"/watchlists/{wl}/items", json={"symbol": "A B"}, headers=me)
        ).status_code == 422

        # Another user can't see or change my list
        assert (await c.get(f"/watchlists/{wl}", headers=other)).status_code == 404
        assert (
            await c.post(f"/watchlists/{wl}/items", json={"symbol": "SPY"}, headers=other)
        ).status_code == 404

        # Load data, then the list shows prices and signals
        await ensure_benchmarks(db)
        secs = await tracked_securities(db)
        await ingest_prices(db, _router(provider), secs, now=NOW)
        await compute_signals(db, secs)
        detail = (await c.get(f"/watchlists/{wl}", headers=me)).json()
        item = detail["items"][0]
        assert item["symbol"] == "AAPL" and item["status"] == "ready"
        assert item["last_date"] == "2021-12-30"
        assert item["signals"]["momentum.rsi14"] is not None

        sec_id = item["security_id"]
        assert (await c.delete(f"/watchlists/{wl}/items/{sec_id}", headers=me)).status_code == 204
        assert (await c.get(f"/watchlists/{wl}", headers=me)).json()["items"] == []


async def test_security_endpoints(db: AsyncSession, provider: FakePriceProvider) -> None:
    await apply_membership(db, "tsx60", [_entry("RY", Market.TSX)])
    await ensure_benchmarks(db)
    secs = await tracked_securities(db)
    await ingest_prices(db, _router(provider), secs, now=NOW)
    await compute_signals(db, secs)

    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        h = await _login(c, db, "me@example.com")
        found = (await c.get("/securities/search", params={"q": "ry"}, headers=h)).json()
        assert found[0]["symbol"] == "RY.TO"

        d = (await c.get("/securities/RY.TO", headers=h)).json()
        assert d["market"] == "TSX" and d["currency"] == "CAD"
        assert d["last_date"] == "2021-12-30" and "S&P/TSX 60" in d["lists"]

        chart = (await c.get("/securities/RY.TO/chart", params={"days": 90}, headers=h)).json()
        assert chart["status"] == "ready"
        assert 55 <= len(chart["dates"]) <= 66
        assert len(chart["indicators"]["sma_200"]) == len(chart["dates"])
        assert chart["indicators"]["sma_200"][-1] is not None  # warmed up on full history

        sig = (await c.get("/securities/RY.TO/signals", headers=h)).json()
        assert sig["as_of"] == "2021-12-30"
        assert len(sig["current"]) >= 10
        assert sig["hit_rates"]

        assert (await c.get("/securities/ZZZZ", headers=h)).status_code == 404
        assert (await c.get("/securities/A%20B", headers=h)).status_code == 422

        status = (await c.get("/system/data", headers=h)).json()
        tsx = next(m for m in status["markets"] if m["market"] == "TSX")
        assert tsx["tracked"] == 2 and tsx["with_data"] == 1  # RY (XIU has no fake data)


async def test_enqueue_without_redis_is_best_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue, "_pool", None)
    monkeypatch.setenv("REDIS_URL", "redis://localhost:1/0")
    from stockscreener.config import get_settings

    get_settings.cache_clear()
    try:
        assert await queue.enqueue("backfill_security", 1) is False
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_incremental_signals_match_full_recompute(
    db: AsyncSession, provider: FakePriceProvider
) -> None:
    await apply_membership(db, "sp500", [_entry("AAPL")])
    await ensure_benchmarks(db)
    secs = await tracked_securities(db)
    aapl = next(s for s in secs if s.symbol == "AAPL")
    full_data = dict(provider.data)

    # Day 1: history up to Dec 15; day 2: through Dec 30, written incrementally
    provider.data = {
        k: v.filter(pl.col("date") <= date(2021, 12, 15)) for k, v in full_data.items()
    }
    await ingest_prices(db, _router(provider), secs, now=NOW)
    await compute_signals(db, secs)
    provider.data = full_data
    await ingest_prices(db, _router(provider), secs, now=NOW)
    await compute_signals(db, secs)

    async def snapshot() -> list[tuple[object, ...]]:
        rows = await db.execute(
            select(Signal.signal_type, Signal.date, Signal.score)
            .where(Signal.security_id == aapl.id)
            .order_by(Signal.signal_type, Signal.date)
        )
        return [(t, d, round(s, 9)) for t, d, s in rows.all()]

    incremental = await snapshot()
    await compute_signals(db, secs, full_ids={aapl.id})  # full rewrite
    assert await snapshot() == incremental
    assert max(d for _, d, _ in incremental) == date(2021, 12, 30)
