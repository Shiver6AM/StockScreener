"""R3: valuation vs sector peers is stored with full history, survives technical
recomputes, and reaches backtests."""

from datetime import date, timedelta

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.service import load_inputs
from stockscreener.db.models import Security, Signal
from stockscreener.fundamentals.sector import PANEL_SCHEMA
from stockscreener.ingestion.prices import ingest_prices
from stockscreener.ingestion.sector_signals import KEY, store_recent
from stockscreener.ingestion.signals import compute_signals
from stockscreener.markets import Market
from stockscreener.providers.base import SymbolRef
from stockscreener.providers.router import PriceRouter

from ..helpers import FakePriceProvider, fixture_bars


async def test_stored_kept_and_loaded(db: AsyncSession) -> None:
    secs = [
        Security(
            symbol=f"S{i}", market="US", currency="USD", country="US", name=f"S{i}", sector="Energy"
        )
        for i in range(6)
    ]
    db.add_all(secs)
    await db.commit()
    today = date(2021, 12, 31)
    days = [today - timedelta(days=k) for k in (40, 3, 2)]  # the first is outside the window
    panels = {
        s.id: pl.DataFrame(
            [(s.id, "Energy", d, 10.0 + i, 1.0 + i) for d in days],
            schema=PANEL_SCHEMA,
            orient="row",
        )
        for i, s in enumerate(secs)
    }
    assert await store_recent(db, panels, secs, today) == 12  # 6 stocks x 2 days
    assert await store_recent(db, panels, secs, today) == 12  # replaced, not doubled
    n = await db.scalar(select(func.count()).select_from(Signal).where(Signal.signal_type == KEY))
    assert n == 12
    cheapest = await db.scalar(
        select(Signal.score).where(Signal.security_id == secs[0].id, Signal.signal_type == KEY)
    )
    assert cheapest == 1.0

    # recomputing technical signals from scratch leaves the sector rows alone
    ref = SymbolRef("S0", Market.US)
    provider = FakePriceProvider({ref: fixture_bars("AAPL")})
    router = PriceRouter({Market.US: [provider], Market.TSX: [provider]})
    await ingest_prices(db, router, [secs[0]])
    await compute_signals(db, [secs[0]], full_ids={secs[0].id})
    kept = await db.scalar(
        select(func.count())
        .select_from(Signal)
        .where(Signal.security_id == secs[0].id, Signal.signal_type == KEY)
    )
    assert kept == 2

    inp = (await load_inputs(db, [secs[0]], date(2021, 12, 1), today))[0]
    assert {o.signal_type for o in inp.db_events} == {KEY}
