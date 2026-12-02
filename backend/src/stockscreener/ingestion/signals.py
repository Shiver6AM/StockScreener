"""Compute and store technical signals for securities.

Continuous signals are stored for the most recent `signal_history_days`; events (sparse)
for the full price history. Recomputation replaces a security's rows in the window.
"""

import json
from datetime import timedelta

import polars as pl
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import Security, Signal
from stockscreener.markets import MARKETS, Market, parse_symbol, session_close_utc
from stockscreener.prices import load_bars, with_adjusted_close
from stockscreener.technicals.indicators import compute_indicators
from stockscreener.technicals.signals import CONTINUOUS, continuous_signals, event_signals


async def benchmark_bars(db: AsyncSession, market: Market) -> pl.DataFrame | None:
    symbol, bmarket = parse_symbol(MARKETS[market].benchmark_symbol)
    sec = await db.scalar(
        select(Security).where(Security.symbol == symbol, Security.market == bmarket.value)
    )
    if sec is None:
        return None
    bars = await load_bars(db, sec.id)
    return with_adjusted_close(bars) if bars.height else None


INCREMENTAL_OVERLAP = timedelta(days=10)


async def compute_and_store(
    db: AsyncSession, sec: Security, benchmark: pl.DataFrame | None, full: bool = False
) -> int:
    """Recompute signals for one security.

    Indicators are always computed on the full history (cheap, in memory). Writes are
    incremental: only rows from shortly before the last stored signal date are replaced,
    because causal signals for older days can't change unless the price history was revised.
    Pass full=True after a full price re-fetch.
    """
    bars = await load_bars(db, sec.id)
    if bars.height < 30:
        return 0
    ind = compute_indicators(with_adjusted_close(bars), benchmark)
    last_date = ind.get_column("date").max()
    cutoff = last_date - timedelta(days=get_settings().signal_history_days)  # type: ignore[operator]
    cont = continuous_signals(ind).filter(pl.col("date") >= cutoff)
    events = event_signals(ind)
    sigs = pl.concat([cont, events])

    last_stored = (
        None
        if full
        else await db.scalar(select(func.max(Signal.date)).where(Signal.security_id == sec.id))
    )
    if last_stored is None:
        await db.execute(delete(Signal).where(Signal.security_id == sec.id))
    else:
        since = last_stored - INCREMENTAL_OVERLAP
        sigs = sigs.filter(pl.col("date") >= since)
        await db.execute(delete(Signal).where(Signal.security_id == sec.id, Signal.date >= since))
        # keep continuous signals to the configured window
        await db.execute(
            delete(Signal).where(
                Signal.security_id == sec.id,
                Signal.date < cutoff,
                Signal.signal_type.in_([s.key for s in CONTINUOUS]),
            )
        )
    if sigs.is_empty():
        await db.commit()
        return 0
    close_times = {
        d: session_close_utc(sec.market, d) for d in sigs.get_column("date").unique().to_list()
    }
    rows = [
        {
            "security_id": sec.id,
            "signal_type": r["signal_type"],
            "date": r["date"],
            "value": r["value"],
            "score": r["score"],
            "available_at": close_times[r["date"]],
            "details": json.loads(r["details"]) if r["details"] else None,
        }
        for r in sigs.to_dicts()
    ]
    for i in range(0, len(rows), 3000):
        await db.execute(insert(Signal).values(rows[i : i + 3000]).on_conflict_do_nothing())
    await db.commit()
    return len(rows)


async def compute_signals(
    db: AsyncSession, securities: list[Security], full_ids: set[int] | None = None
) -> int:
    total = 0
    full_ids = full_ids or set()
    benchmarks = {m: await benchmark_bars(db, m) for m in Market}
    for sec in securities:
        total += await compute_and_store(
            db, sec, benchmarks[Market(sec.market)], full=sec.id in full_ids
        )
    return total
