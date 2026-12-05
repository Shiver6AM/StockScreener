"""Valuation vs sector peers (R3): the `fundamental.value_vs_sector` signal.

It needs every stock's valuation on the same day, so it's computed after the per-stock
fundamental signals, from each stock's point-in-time daily panel (`daily_fundamentals`):

- nightly (`store_recent`): the last few weeks, peers = the stocks the daily jobs track;
- weekly (`rebuild_history`): the full history, peers = every stock with financial data
  (including former index members), so backtests can read it like other stored signals.

A day's rank only uses filings, prices and FX rates public by that day's close.
"""

import logging
from collections import defaultdict
from datetime import date, timedelta

import polars as pl
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import FundamentalFact, Security, Signal
from stockscreener.fundamentals.sector import (
    PANEL_SCHEMA,
    panel_rows,
    sector_key,
    sector_value_ranks,
)
from stockscreener.fundamentals.signals import SECTOR_VALUE_SIGNAL
from stockscreener.ingestion.fundamental_signals import daily_fundamentals, load_fx
from stockscreener.markets import session_close_utc

log = logging.getLogger(__name__)

KEY = SECTOR_VALUE_SIGNAL.key
RECENT_DAYS = 30
BATCH = 5000


async def _write(
    db: AsyncSession, ranks: pl.DataFrame, markets: dict[int, str], ids: list[int], since: date
) -> int:
    await db.execute(
        delete(Signal).where(
            Signal.signal_type == KEY, Signal.security_id.in_(ids), Signal.date >= since
        )
    )
    closes: dict[tuple[str, date], object] = {}
    rows = []
    for sid, d, value, score in ranks.filter(pl.col("date") >= since).iter_rows():
        m = markets[sid]
        if (m, d) not in closes:
            closes[(m, d)] = session_close_utc(m, d)
        rows.append(
            {
                "security_id": sid,
                "signal_type": KEY,
                "date": d,
                "value": value,
                "score": score,
                "available_at": closes[(m, d)],
                "details": None,
            }
        )
    for i in range(0, len(rows), BATCH):
        await db.execute(insert(Signal).values(rows[i : i + BATCH]).on_conflict_do_nothing())
    await db.commit()
    return len(rows)


async def store_recent(
    db: AsyncSession, panels: dict[int, pl.DataFrame], secs: list[Security], today: date
) -> int:
    """Rank the last RECENT_DAYS of the given panels (from the nightly fundamental job)."""
    since = today - timedelta(days=RECENT_DAYS)
    frames = [p.filter(pl.col("date") >= since) for p in panels.values() if not p.is_empty()]
    if not frames:
        return 0
    ranks = sector_value_ranks(pl.concat(frames))
    return await _write(db, ranks, {s.id: s.market for s in secs}, [s.id for s in secs], since)


async def rebuild_history(db: AsyncSession) -> dict[str, int]:
    """Full history for every stock with financial data, one sector at a time (memory)."""
    with_facts = select(FundamentalFact.security_id).distinct()
    secs = list((await db.scalars(select(Security).where(Security.id.in_(with_facts)))).all())
    by_sector: dict[str | None, list[Security]] = defaultdict(list)
    for s in secs:
        by_sector[sector_key(s.sector)].append(s)
    fx = await load_fx(db)
    written = 0
    for sector, group in sorted(by_sector.items(), key=lambda kv: kv[0] or ""):
        ids = [s.id for s in group]
        if sector is None:  # no peers to compare with
            await db.execute(
                delete(Signal).where(Signal.signal_type == KEY, Signal.security_id.in_(ids))
            )
            continue
        frames = [panel_rows(s.id, s.sector, await daily_fundamentals(db, s, fx)) for s in group]
        frames = [f for f in frames if not f.is_empty()]
        ranks = (
            sector_value_ranks(pl.concat(frames))
            if frames
            else sector_value_ranks(pl.DataFrame(schema=PANEL_SCHEMA))
        )
        written += await _write(db, ranks, {s.id: s.market for s in group}, ids, date.min)
        log.info("value vs sector: %s, %d stocks, %d rows", sector, len(group), ranks.height)
    await db.commit()
    return {"securities": len(secs), "sectors": len(by_sector), "rows": written}
