"""USD/CAD exchange rates from the Bank of Canada."""

from datetime import UTC, date, datetime, timedelta

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import FxRate
from stockscreener.providers.base import FxProvider

PAIR = "USDCAD"
HISTORY_START = date(2017, 1, 3)  # first date of the Valet FXUSDCAD series
NOON_START = date(2007, 5, 1)  # first date of the legacy noon rate (IEXE0101) on Valet


async def ingest_fx(db: AsyncSession, provider: FxProvider, today: date | None = None) -> int:
    today = today or datetime.now(UTC).date()
    last = await db.scalar(select(func.max(FxRate.date)).where(FxRate.pair == PAIR))
    start = (last - timedelta(days=7)) if last else HISTORY_START
    written = 0
    rates = await provider.usd_cad(start, today)
    if not rates.is_empty():
        stmt = insert(FxRate).values(_rows(rates, provider.name))
        stmt = stmt.on_conflict_do_update(
            index_elements=["pair", "date"],
            set_={
                "rate": stmt.excluded.rate,
                "source": stmt.excluded.source,
                "ingested_at": func.now(),
            },
        )
        await db.execute(stmt)
        written += rates.height
    # Older years (for 20-year price histories): the legacy noon rate, loaded once
    has_old = await db.scalar(
        select(func.count()).where(FxRate.pair == PAIR, FxRate.date < HISTORY_START)
    )
    if not has_old:
        noon = await provider.usd_cad_noon(NOON_START, HISTORY_START - timedelta(days=1))
        if not noon.is_empty():
            await db.execute(
                insert(FxRate)
                .values(_rows(noon, f"{provider.name}_noon"[:32]))
                .on_conflict_do_nothing()
            )
            written += noon.height
    await db.commit()
    return written


def _rows(rates: pl.DataFrame, source: str) -> list[dict[str, object]]:
    return [
        {"pair": PAIR, "date": r["date"], "rate": r["rate"], "source": source}
        for r in rates.to_dicts()
    ]


async def usd_cad_on(db: AsyncSession, day: date) -> float | None:
    """Most recent published USD/CAD rate on or before `day` (point-in-time safe)."""
    return await db.scalar(
        select(FxRate.rate)
        .where(FxRate.pair == PAIR, FxRate.date <= day)
        .order_by(FxRate.date.desc())
        .limit(1)
    )
