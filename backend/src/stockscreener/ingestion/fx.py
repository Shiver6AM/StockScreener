"""USD/CAD exchange rates from the Bank of Canada."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import FxRate
from stockscreener.providers.base import FxProvider

PAIR = "USDCAD"
HISTORY_START = date(2017, 1, 3)  # first date of the Valet FXUSDCAD series


async def ingest_fx(db: AsyncSession, provider: FxProvider, today: date | None = None) -> int:
    today = today or datetime.now(UTC).date()
    last = await db.scalar(select(func.max(FxRate.date)).where(FxRate.pair == PAIR))
    start = (last - timedelta(days=7)) if last else HISTORY_START
    rates = await provider.usd_cad(start, today)
    if rates.is_empty():
        return 0
    rows = [
        {"pair": PAIR, "date": r["date"], "rate": r["rate"], "source": provider.name}
        for r in rates.to_dicts()
    ]
    stmt = insert(FxRate).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["pair", "date"],
        set_={
            "rate": stmt.excluded.rate,
            "source": stmt.excluded.source,
            "ingested_at": func.now(),
        },
    )
    await db.execute(stmt)
    await db.commit()
    return len(rows)


async def usd_cad_on(db: AsyncSession, day: date) -> float | None:
    """Most recent published USD/CAD rate on or before `day` (point-in-time safe)."""
    return await db.scalar(
        select(FxRate.rate)
        .where(FxRate.pair == PAIR, FxRate.date <= day)
        .order_by(FxRate.date.desc())
        .limit(1)
    )
