"""Daily price ingestion: a backfill of PRICE_HISTORY_YEARS, then incremental updates.

Rules:
- Each run fetches from (last stored date - OVERLAP) to the last completed session.
- If the fetched data contains a new split, or overlapping closes changed (a provider
  re-adjusted history), the security's full history is re-fetched and replaced.
- Bad rows (non-positive prices, high < low) are dropped and reported.
- If PRICE_HISTORY_YEARS is raised, each security's history is downloaded again once, from
  the new start (`Security.history_from` remembers how far back was requested).
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import polars as pl
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import PriceBar, Security
from stockscreener.markets import Market, display_symbol, last_completed_session, sessions
from stockscreener.prices import load_bars
from stockscreener.providers.base import SymbolRef
from stockscreener.providers.router import PriceRouter

log = logging.getLogger(__name__)

OVERLAP_DAYS = 7
REVISION_TOLERANCE = 0.005  # 0.5% change in an overlapping close => history was revised
SUSPICIOUS_JUMP = 0.5  # >50% day move without a split gets flagged
CHUNK = 40
HISTORY_SLACK_DAYS = 30  # history already starting within this of the target counts as complete


def needs_longer_history(sec: Security, has_bars: bool, backfill_start: date) -> bool:
    """True when the stored history was requested from a later date than the setting asks
    for (e.g. after raising PRICE_HISTORY_YEARS from 10 to 20)."""
    if not has_bars:
        return False  # a first backfill happens anyway
    if sec.history_from is None:
        return True
    return sec.history_from > backfill_start + timedelta(days=HISTORY_SLACK_DAYS)


@dataclass
class IngestReport:
    securities: int = 0
    rows_written: int = 0
    full_refetches: list[str] = field(default_factory=list)
    history_extended: list[str] = field(default_factory=list)
    refetched_ids: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)  # informational, e.g. big real moves
    missing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def clean_bars(bars: pl.DataFrame, label: str, report: IngestReport) -> pl.DataFrame:
    bad = (
        (pl.col("close") <= 0)
        | (pl.col("open") <= 0)
        | (pl.col("high") < pl.col("low"))
        | pl.col("close").is_null()
    )
    n_bad = bars.filter(bad).height
    if n_bad:
        report.warnings.append(f"{label}: dropped {n_bad} invalid rows")
    good = bars.filter(~bad)
    jumps = good.with_columns((pl.col("close") / pl.col("close").shift(1) - 1).abs().alias("j"))
    flagged = jumps.filter((pl.col("j") > SUSPICIOUS_JUMP) & (pl.col("split_ratio") == 1.0))
    for d in flagged.get_column("date").to_list()[:3]:
        report.notes.append(f"{label}: >50% move on {d} with no split")
    return good


def needs_full_refetch(stored: pl.DataFrame, fetched: pl.DataFrame, last_stored: date) -> bool:
    new = fetched.filter(pl.col("date") > last_stored)
    if new.filter(pl.col("split_ratio") != 1.0).height:
        return True
    overlap = stored.join(fetched, on="date", suffix="_new").filter(pl.col("date") <= last_stored)
    if overlap.is_empty():
        return False
    rel = ((pl.col("close_new") / pl.col("close")) - 1).abs()
    return overlap.filter(rel > REVISION_TOLERANCE).height > 0


async def _write(
    db: AsyncSession, security_id: int, bars: pl.DataFrame, source: str, replace: bool
) -> int:
    if replace:
        await db.execute(delete(PriceBar).where(PriceBar.security_id == security_id))
    if bars.is_empty():
        return 0
    rows = [{**r, "security_id": security_id, "source": source} for r in bars.to_dicts()]
    for i in range(0, len(rows), 2000):
        stmt = insert(PriceBar).values(rows[i : i + 2000])
        stmt = stmt.on_conflict_do_update(
            index_elements=["security_id", "date"],
            set_={
                c: stmt.excluded[c]
                for c in (
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                    "dividend",
                    "split_ratio",
                    "source",
                )
            }
            | {"ingested_at": func.now()},
        )
        await db.execute(stmt)
    return len(rows)


async def ingest_prices(
    db: AsyncSession,
    router: PriceRouter,
    securities: list[Security],
    now: datetime | None = None,
) -> IngestReport:
    report = IngestReport(securities=len(securities))
    now = now or datetime.now(UTC)
    years = get_settings().price_history_years
    last_dates = dict(
        (
            await db.execute(
                select(PriceBar.security_id, func.max(PriceBar.date))
                .where(PriceBar.security_id.in_([s.id for s in securities]))
                .group_by(PriceBar.security_id)
            )
        ).all()
    )

    for market in Market:
        group = [s for s in securities if s.market == market.value]
        if not group:
            continue
        end = last_completed_session(market, now)
        backfill_start = end - timedelta(days=365 * years + 5)
        # Securities needing a backfill vs an incremental update are fetched separately so
        # one long request doesn't cover the whole group.
        longer = {
            s.id for s in group if needs_longer_history(s, s.id in last_dates, backfill_start)
        }
        todo_full = [s for s in group if s.id not in last_dates or s.id in longer]
        todo_inc = [
            s for s in group if s.id in last_dates and s.id not in longer and last_dates[s.id] < end
        ]
        for batch_full, secs in ((True, todo_full), (False, todo_inc)):
            for i in range(0, len(secs), CHUNK):
                chunk = secs[i : i + CHUNK]
                start = (
                    backfill_start
                    if batch_full
                    else min(last_dates[s.id] for s in chunk) - timedelta(days=OVERLAP_DAYS)
                )
                await _ingest_chunk(
                    db, router, chunk, start, end, backfill_start, batch_full, last_dates, report
                )
        for s in todo_full:
            if s.id in longer and s.history_from == backfill_start:
                report.history_extended.append(display_symbol(s.symbol, s.market))
                report.refetched_ids.add(s.id)  # older events: recompute signals in full
        await db.commit()
    return report


async def _ingest_chunk(
    db: AsyncSession,
    router: PriceRouter,
    chunk: list[Security],
    start: date,
    end: date,
    backfill_start: date,
    is_backfill: bool,
    last_dates: dict[int, date],
    report: IngestReport,
) -> None:
    refs = {SymbolRef(s.symbol, Market(s.market)): s for s in chunk}
    got, used = await router.daily_bars(list(refs), start, end)
    for ref, sec in refs.items():
        label = display_symbol(sec.symbol, sec.market)
        if ref not in got:
            report.missing.append(label)
            continue
        bars = clean_bars(got[ref], label, report)
        source = used[ref]
        replace = is_backfill
        if not is_backfill:
            last = last_dates[sec.id]
            stored = await load_bars(db, sec.id, start=start)
            if needs_full_refetch(stored, bars, last):
                full, used_full = await router.daily_bars([ref], backfill_start, end)
                if ref not in full:
                    report.warnings.append(f"{label}: full re-fetch failed; kept old data")
                    continue
                bars, source, replace = clean_bars(full[ref], label, report), used_full[ref], True
                report.full_refetches.append(label)
                report.refetched_ids.add(sec.id)
        expected = sessions(sec.market, bars["date"].min(), bars["date"].max())  # type: ignore[arg-type]
        missing = len(expected) - bars.height
        if missing > max(3, len(expected) // 50):
            report.warnings.append(f"{label}: {missing} trading days missing from provider data")
        report.rows_written += await _write(db, sec.id, bars, source, replace)
        if replace:
            sec.history_from = backfill_start
    await db.commit()
