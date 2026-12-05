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
from stockscreener.technicals.patterns import CANDLESTICKS, EVENTS
from stockscreener.technicals.signals import CONTINUOUS, signal_frame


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
# the rows this job owns (other jobs store fundamental, news and sector signals per security)
TECHNICAL_TYPES = (
    [s.key for s in CONTINUOUS]
    + [f"event.{k}" for k in EVENTS]
    + [f"candle.{key}" for key, _ in CANDLESTICKS.values()]
)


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
    all_sigs = signal_frame(bars, benchmark)
    last_date = bars.get_column("date").max()
    cutoff = last_date - timedelta(days=get_settings().signal_history_days)  # type: ignore[operator]
    continuous_keys = [s.key for s in CONTINUOUS]
    sigs = all_sigs.filter(
        ~pl.col("signal_type").is_in(continuous_keys) | (pl.col("date") >= cutoff)
    )

    last_stored = (
        None
        if full
        else await db.scalar(
            select(func.max(Signal.date)).where(
                Signal.security_id == sec.id, Signal.signal_type.in_(TECHNICAL_TYPES)
            )
        )
    )
    mine = (Signal.security_id == sec.id) & Signal.signal_type.in_(TECHNICAL_TYPES)
    if last_stored is None:
        await db.execute(delete(Signal).where(mine))
    else:
        since = last_stored - INCREMENTAL_OVERLAP
        sigs = sigs.filter(pl.col("date") >= since)
        await db.execute(delete(Signal).where(mine, Signal.date >= since))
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
