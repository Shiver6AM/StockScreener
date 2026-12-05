"""Paper trading end to end against a real database: accounts and orders through the API,
the session runner (fills at the next open, point-in-time FX, waiting for prices), an auto
account trading a model's stored scores, the portfolio view, performance and the journal."""

from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.backtest.config import StrategyConfig
from stockscreener.db.models import (
    FxRate,
    JournalEntry,
    ModelProfile,
    ModelVersion,
    PaperAccount,
    PaperEquity,
    PaperOrder,
    PaperPosition,
    PriceBar,
    Score,
    Security,
    Watchlist,
    WatchlistItem,
)
from stockscreener.paper.service import (
    AccountSettings,
    create_account,
    place_order,
    process_account,
    run_paper,
)
from stockscreener.scoring.service import ensure_default_profiles

START = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)  # Monday, before the open (14:30 UTC)
DAYS = [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]


def close_of(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 21, 0, tzinfo=UTC)


async def _login(c: httpx.AsyncClient, db: AsyncSession, email: str) -> tuple[int, dict[str, str]]:
    u = await auth.create_user(db, email=email, display_name=email, password="x" * 12)
    t = (await c.post("/auth/login", json={"email": email, "password": "x" * 12})).json()["token"]
    return u.id, {"Authorization": f"Bearer {t}"}


async def _market(db: AsyncSession) -> dict[str, Security]:
    secs = {
        "AAA": Security(symbol="AAA", market="US", currency="USD", country="US", name="Aaa"),
        "RY": Security(symbol="RY", market="TSX", currency="CAD", country="CA", name="Royal"),
        "SPY": Security(symbol="SPY", market="US", currency="USD", country="US", name="SPY"),
        "XIU": Security(symbol="XIU", market="TSX", currency="CAD", country="CA", name="XIU"),
    }
    db.add_all(secs.values())
    await db.flush()
    base = {"AAA": 100.0, "RY": 50.0, "SPY": 600.0, "XIU": 40.0}
    for i, d in enumerate(DAYS):
        for sym, sec in secs.items():
            o = base[sym] + i
            db.add(
                PriceBar(
                    security_id=sec.id,
                    date=d,
                    open=o,
                    high=o + 2,
                    low=o - 1,
                    close=o + 1,
                    volume=1000,
                    source="test",
                )
            )
    # USD/CAD: 1.40 known from Nov 27 17:00 Toronto; 1.50 from Nov 30 17:00 (after the close)
    db.add(FxRate(pair="USDCAD", date=date(2026, 11, 27), rate=1.40, source="test"))
    db.add(FxRate(pair="USDCAD", date=date(2026, 11, 30), rate=1.50, source="test"))
    await db.commit()
    return secs


async def test_manual_account_fills_at_next_open(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    uid, h = await _login(client, db, "paper@example.com")
    await _market(db)
    acct = await create_account(
        db, uid, AccountSettings(name="Manual", base_currency="CAD", starting_cash=10_000), START
    )
    # placed before Monday's open: fills at Monday's open
    await place_order(db, uid, acct.id, "AAA", "buy", 10, "Testing a breakout", START)
    # placed during Monday's session: fills Tuesday
    await place_order(db, uid, acct.id, "RY.TO", "buy", 20, None, START + timedelta(hours=4))

    rep = await process_account(db, acct, datetime(2026, 11, 30, 23, 0, tzinfo=UTC))
    assert rep.sessions == 1 and rep.fills == 1
    pos = await db.get(PaperPosition, (acct.id, 1))
    assert pos is not None and pos.shares == 10
    filled = await db.scalar(select(PaperOrder).where(PaperOrder.status == "filled"))
    assert filled is not None
    # open 100 + 10 bps slippage, converted at the rate known at the open (1.40, not 1.50)
    assert abs((filled.fill_price or 0) - 100.1) < 1e-9
    assert filled.fx_rate == 1.40
    assert abs((filled.cash_change or 0) + 10 * 100.1 * 1.40) < 1e-6

    # Tuesday's prices exist, Wednesday-Thursday too; Friday's don't: it waits for them
    rep = await process_account(db, acct, datetime(2026, 12, 4, 23, 0, tzinfo=UTC))
    assert rep.sessions == 3 and rep.fills == 1
    assert rep.waiting_for is not None and "2026-12-04" in rep.waiting_for
    await db.refresh(acct)
    assert acct.processed_through == date(2026, 12, 3)
    eq = (await db.scalars(select(PaperEquity).order_by(PaperEquity.date))).all()
    assert [e.date for e in eq] == DAYS

    # API: portfolio, orders, performance, journal; other users can't see it
    r = await client.get(f"/paper/accounts/{acct.id}", headers=h)
    assert r.status_code == 200
    view = r.json()
    assert {p["symbol"] for p in view["positions"]} == {"AAA", "RY.TO"}
    assert view["equity"] > 0 and view["account"]["base_currency"] == "CAD"
    orders = (await client.get(f"/paper/accounts/{acct.id}/orders", headers=h)).json()
    assert {o["status"] for o in orders} == {"filled"}
    perf = (await client.get(f"/paper/accounts/{acct.id}/performance", headers=h)).json()
    assert len(perf["curve"]) == 4 and set(perf["benchmarks"]) == {"SPY", "XIU.TO"}
    assert abs(perf["benchmarks"]["XIU.TO"][0]["value"] - 10_000) < 1e-6
    notes = (await client.get("/paper/journal", headers=h)).json()
    assert [n["kind"] for n in notes] == ["trade"] and notes[0]["body"] == "Testing a breakout"

    _, h2 = await _login(client, db, "other@example.com")
    assert (await client.get(f"/paper/accounts/{acct.id}", headers=h2)).status_code == 404
    bad = await client.post(
        f"/paper/accounts/{acct.id}/orders",
        json={"symbol": "AAA", "side": "buy", "quantity": 1},
        headers=h2,
    )
    assert bad.status_code == 404


async def test_api_orders_and_validation(client: httpx.AsyncClient, db: AsyncSession) -> None:
    _, h = await _login(client, db, "paper@example.com")
    await _market(db)
    r = await client.post(
        "/paper/accounts", json={"name": "Main", "base_currency": "USD"}, headers=h
    )
    assert r.status_code == 201
    aid = r.json()["id"]
    dup = await client.post("/paper/accounts", json={"name": "Main"}, headers=h)
    assert dup.status_code == 422
    url = f"/paper/accounts/{aid}/orders"
    assert (
        await client.post(url, json={"symbol": "ZZZZ", "side": "buy", "quantity": 1}, headers=h)
    ).status_code == 422  # not tracked
    assert (
        await client.post(url, json={"symbol": "AAA", "side": "sell", "quantity": 1}, headers=h)
    ).status_code == 422  # nothing held
    assert (
        await client.post(url, json={"symbol": "AAA", "side": "buy", "quantity": 1.5}, headers=h)
    ).status_code == 422  # whole shares
    r = await client.post(url, json={"symbol": "AAA", "side": "buy", "quantity": 2}, headers=h)
    assert r.status_code == 201
    oid = r.json()["id"]
    assert (await client.delete(f"/paper/orders/{oid}", headers=h)).json()["status"] == "cancelled"
    assert (await client.delete(f"/paper/orders/{oid}", headers=h)).status_code == 422
    auto = await client.post("/paper/accounts", json={"name": "Bot", "mode": "auto"}, headers=h)
    assert auto.status_code == 422  # needs a list of stocks
    r = await client.post(
        "/paper/accounts", json={"name": "Bot", "mode": "auto", "universe": "sp500"}, headers=h
    )
    assert r.status_code == 201 and r.json()["strategy"]["max_positions"] == 10
    j = await client.post(
        "/paper/journal", json={"title": "Plan", "body": "Buy dips", "symbol": "AAA"}, headers=h
    )
    assert j.status_code == 201
    jid = j.json()["id"]
    await client.patch(f"/paper/journal/{jid}", json={"tags": ["plan"]}, headers=h)
    entries = (await client.get("/paper/journal", headers=h)).json()
    assert entries[0]["tags"] == ["plan"] and entries[0]["symbol"] == "AAA"
    assert (await client.delete(f"/paper/journal/{jid}", headers=h)).status_code == 204
    assert (await client.delete(f"/paper/accounts/{aid}", headers=h)).status_code == 204


async def _auto_setup(db: AsyncSession, uid: int, secs: dict[str, Security]) -> int:
    await ensure_default_profiles(db, uid)
    prof = await db.scalar(
        select(ModelProfile).where(ModelProfile.user_id == uid).order_by(ModelProfile.id)
    )
    assert prof is not None
    vid = await db.scalar(select(ModelVersion.id).where(ModelVersion.profile_id == prof.id))
    assert vid is not None
    plan = {
        DAYS[0]: {"AAA": (70, "Buy"), "RY": (50, "Hold")},
        DAYS[1]: {"AAA": (70, "Buy"), "RY": (95, "Strong Buy")},  # RY: public too late
        DAYS[2]: {"AAA": (30, "Sell"), "RY": (50, "Hold")},
        DAYS[3]: {"AAA": (50, "Hold"), "RY": (50, "Hold")},
    }
    for d, rows in plan.items():
        for sym, (comp, rating) in rows.items():
            db.add(
                Score(
                    model_version_id=vid,
                    security_id=secs[sym].id,
                    date=d,
                    composite=comp,
                    rating=rating,
                    confidence=80,
                    # look-ahead check: RY's Tuesday score only became public weeks later
                    available_at=close_of(d)
                    if (sym, d) != ("RY", DAYS[1])
                    else datetime(2027, 1, 1, tzinfo=UTC),
                    summary={"top": [{"signal_type": "x", "label": "Momentum", "points": 9.5}]},
                )
            )
    wl = Watchlist(user_id=uid, name="Bot list")
    db.add(wl)
    await db.flush()
    db.add_all(
        [
            WatchlistItem(watchlist_id=wl.id, security_id=secs["AAA"].id),
            WatchlistItem(watchlist_id=wl.id, security_id=secs["RY"].id),
        ]
    )
    await db.commit()
    return wl.id


async def test_auto_account_trades_the_model(client: httpx.AsyncClient, db: AsyncSession) -> None:
    uid, _ = await _login(client, db, "paper@example.com")
    secs = await _market(db)
    wl = await _auto_setup(db, uid, secs)
    strategy = StrategyConfig(
        entry_ratings=["Buy", "Strong Buy"],
        exit_ratings=["Sell", "Strong Sell"],
        min_confidence=0,
        max_positions=2,
        stop_loss_pct=None,
        max_hold_sessions=None,
    )
    acct = await create_account(
        db,
        uid,
        AccountSettings(
            name="Bot",
            base_currency="USD",
            starting_cash=10_000,
            mode="auto",
            strategy=strategy,
            universe="watchlist",
            watchlist_id=wl,
            slippage_bps=0,
        ),
        START,
    )
    aid = acct.id
    res = await run_paper(db, datetime(2026, 12, 4, 12, 0, tzinfo=UTC))
    assert res["sessions"] == 4 and res["errors"] == {}
    db.expire_all()
    orders = (await db.scalars(select(PaperOrder).order_by(PaperOrder.id))).all()
    assert [(o.side, o.reason, o.status) for o in orders] == [
        ("buy", "entry", "filled"),
        ("sell", "rating", "filled"),
    ]
    buy, sell = orders
    # decided at Monday's close, filled at Tuesday's open: one slot = 10,000 / 2 slots
    assert buy.created_at == close_of(DAYS[0])
    assert buy.fill_price == 101 and buy.fill_shares == 49
    assert sell.created_at == close_of(DAYS[2]) and sell.fill_price == 103
    assert abs((sell.realized or 0) - 49 * 2) < 1e-6
    acct2 = await db.get(PaperAccount, aid)
    assert acct2 is not None and abs(acct2.cash - 10_098) < 1e-6
    auto_notes = (await db.scalars(select(JournalEntry).where(JournalEntry.kind == "auto"))).all()
    assert len(auto_notes) == 2 and "Momentum" in (auto_notes[0].body or "")


async def test_sell_flag_in_portfolio(client: httpx.AsyncClient, db: AsyncSession) -> None:
    uid, h = await _login(client, db, "paper@example.com")
    secs = await _market(db)
    await _auto_setup(db, uid, secs)
    acct = await create_account(
        db, uid, AccountSettings(name="Manual", base_currency="USD", starting_cash=10_000), START
    )
    db.add(
        PaperPosition(
            account_id=acct.id,
            security_id=secs["AAA"].id,
            shares=5,
            cost_base=500,
            entry_price=100,
            opened_on=DAYS[0],
            peak=100,
        )
    )
    # make the latest score (Thursday) a Sell
    sc = await db.scalar(
        select(Score).where(Score.security_id == secs["AAA"].id, Score.date == DAYS[3])
    )
    assert sc is not None
    sc.rating = "Sell"
    await db.commit()
    view = (await client.get(f"/paper/accounts/{acct.id}", headers=h)).json()
    (pos,) = view["positions"]
    assert pos["rating"] == "Sell" and pos["sell_flag"] is True
    assert abs(pos["value"] - 5 * 104) < 1e-9 and abs(pos["pnl"] - 20) < 1e-9
    listing = (await client.get("/paper/accounts", headers=h)).json()
    assert listing[0]["sell_flags"] == 1
