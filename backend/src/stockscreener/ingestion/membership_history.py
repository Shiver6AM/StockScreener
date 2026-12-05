"""R7 survivorship fix: past S&P 500 members and their prices (ADR 0011).

1. `import_history`: rebuild every membership run since 1996 (`survivorship.build_runs`),
   add the companies that left the index as securities, and store their runs as closed
   `universe_members` rows (source "history", replaced on each import). Current members keep
   their sync row, with its start corrected from the history.
2. `backfill_prices`: download prices for former members once: Yahoo first (many still
   trade), then Tiingo (keeps delisted tickers) within its free tier's limits. Prices are
   kept only if they cover most of the company's time in the index, so a ticker that now
   belongs to another company isn't mistaken for it.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import polars as pl
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    PriceBar,
    Security,
    UniverseList,
    UniverseMember,
    WatchlistItem,
)
from stockscreener.ingestion.prices import CHUNK, IngestReport, _write, clean_bars
from stockscreener.ingestion.universes import apply_membership, get_or_create_list, upsert_security
from stockscreener.markets import Market, last_completed_session, sessions
from stockscreener.providers.base import (
    PriceProvider,
    ProviderError,
    SymbolRef,
    UniverseEntry,
    UniverseProvider,
)
from stockscreener.providers.index_history import IndexHistory
from stockscreener.securities import TRACKED_LISTS
from stockscreener.survivorship import (
    Run,
    build_runs,
    coverage_by_year,
    coverage_warning,
    merge_renames,
)

log = logging.getLogger(__name__)

LIST = "sp500"
MIN_MEMBERS = 450  # a broken page/parse mustn't rewrite the history
MIN_COVER = 0.5  # prices must cover at least half the sessions it was a member
RETRY_AFTER = timedelta(days=180)


@dataclass
class HistoryResult:
    tickers: int = 0
    former_members: int = 0
    runs: int = 0
    renamed: dict[str, str] = field(default_factory=dict)
    first: date | None = None
    last: date | None = None


async def import_history(
    db: AsyncSession,
    source: IndexHistory,
    universe: UniverseProvider,
    today: date | None = None,
) -> HistoryResult:
    today = today or datetime.now(UTC).date()
    snaps = await source.snapshots()
    changes = await source.changes()
    current = await universe.members(LIST)
    if len(current) < MIN_MEMBERS or not snaps or len(snaps[-1][1]) < MIN_MEMBERS:
        raise ValueError(f"{LIST} history: too few members parsed; nothing changed")
    await apply_membership(db, LIST, current, today)  # current members as the weekly sync
    h = merge_renames(build_runs(snaps, changes), current)
    ul = await get_or_create_list(db, LIST)
    await db.execute(
        delete(UniverseMember).where(
            UniverseMember.list_id == ul.id, UniverseMember.source == "history"
        )
    )
    open_rows = {
        m.security_id: m
        for m in await db.scalars(
            select(UniverseMember).where(
                UniverseMember.list_id == ul.id, UniverseMember.valid_to.is_(None)
            )
        )
    }
    known = {
        s.symbol: s
        for s in await db.scalars(select(Security).where(Security.market == Market.US.value))
    }
    by_symbol = {e.symbol: e for e in current}
    res = HistoryResult(renamed=h.renamed, first=h.first, last=h.last)
    for ticker, runs in sorted(h.runs.items()):
        sec = known.get(ticker)
        if sec is None:
            name = h.names.get(ticker) or ticker
            sec = await upsert_security(
                db, UniverseEntry(ticker, Market.US, name, None, None, None, None)
            )
            known[ticker] = sec
            res.former_members += 1
        res.tickers += 1
        for start, end in runs:
            res.runs += 1
            row = open_rows.get(sec.id)
            if end is None and row is not None:
                # still a member: the history knows when this run started; one starting on
                # the first snapshot may have started earlier
                row.valid_from = start if start > h.first else min(row.valid_from, start)
                continue
            if end is None:
                # open in the history but not in today's list: it left after the last change
                # we know of
                end = today if ticker not in by_symbol else None
                if end is None:
                    continue
            db.add(
                UniverseMember(
                    list_id=ul.id,
                    security_id=sec.id,
                    valid_from=start,
                    valid_to=end,
                    source="history",
                )
            )
    await db.commit()
    return res


# --- prices -----------------------------------------------------------------------------


@dataclass
class BackfillResult:
    candidates: int = 0
    from_yahoo: int = 0
    from_tiingo: int = 0
    not_found: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # prices of another company/too short
    tiingo_left: int = 0  # this month
    remaining: int = 0  # still to try (next runs)
    report: IngestReport = field(default_factory=IngestReport)


def covers(bars_dates: list[date], runs: list[Run], start: date, end: date) -> float:
    """Share of the sessions it was a member (between start and end) that have a bar."""
    have = set(bars_dates)
    total = hit = 0
    for a, b in runs:
        lo, hi = max(a, start), min(b - timedelta(days=1) if b else end, end)
        if lo > hi:
            continue
        days = sessions(Market.US, lo, hi)
        total += len(days)
        hit += sum(1 for d in days if d in have)
    return hit / total if total else 0.0


async def former_members(db: AsyncSession, since: date) -> dict[int, list[Run]]:
    """S&P 500 runs (since `since`) of securities the daily jobs don't track."""
    tracked = (
        select(UniverseMember.security_id)
        .join(UniverseList, UniverseList.id == UniverseMember.list_id)
        .where(UniverseList.slug.in_(TRACKED_LISTS), UniverseMember.valid_to.is_(None))
    )
    rows = (
        await db.execute(
            select(UniverseMember.security_id, UniverseMember.valid_from, UniverseMember.valid_to)
            .join(UniverseList, UniverseList.id == UniverseMember.list_id)
            .where(
                UniverseList.slug == LIST,
                UniverseMember.valid_to.is_not(None),
                UniverseMember.valid_to > since,
                UniverseMember.security_id.not_in(tracked),
                UniverseMember.security_id.not_in(select(WatchlistItem.security_id)),
            )
        )
    ).all()
    out: dict[int, list[Run]] = {}
    for sid, a, b in rows:
        out.setdefault(sid, []).append((a, b))
    return {k: sorted(v) for k, v in out.items()}


async def backfill_prices(
    db: AsyncSession,
    yahoo: PriceProvider,
    tiingo: PriceProvider | None,
    now: datetime | None = None,
) -> BackfillResult:
    st = get_settings()
    now = now or datetime.now(UTC)
    end = last_completed_session(Market.US, now)
    start = end - timedelta(days=365 * st.price_history_years + 5)
    runs = await former_members(db, start)
    secs = {s.id: s for s in await db.scalars(select(Security).where(Security.id.in_(list(runs))))}
    has_bars = set(
        await db.scalars(
            select(PriceBar.security_id).where(PriceBar.security_id.in_(list(runs))).distinct()
        )
    )
    month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    tiingo_used = await db.scalar(
        select(func.count(Security.id)).where(
            Security.backfill_checked_at >= month_start, Security.backfill_tried.contains("tiingo")
        )
    )
    tiingo_left = (
        min(st.backfill_tiingo_per_run, st.backfill_tiingo_monthly - int(tiingo_used or 0))
        if tiingo
        else 0
    )

    def due(s: Security) -> bool:
        if s.id in has_bars:
            return False
        if s.backfill_checked_at is None:
            return True
        tried = s.backfill_tried or ""
        return (tiingo is not None and "tiingo" not in tried) or (
            now - s.backfill_checked_at > RETRY_AFTER
        )

    todo = sorted((s for s in secs.values() if due(s)), key=lambda s: s.symbol)
    res = BackfillResult(candidates=len(todo))

    async def keep(sec: Security, bars: pl.DataFrame, source: str) -> bool:
        clean = clean_bars(bars, sec.symbol, res.report)
        share = covers(clean.get_column("date").to_list(), runs[sec.id], start, end)
        if share < MIN_COVER:
            return False
        res.report.rows_written += await _write(db, sec.id, clean, source, True)
        sec.history_from = start
        last = clean.get_column("date").max()
        if isinstance(last, date) and (end - last).days > 30:
            sec.delisted_on = last
        return True

    # 1. Yahoo, in batches
    left: list[Security] = []
    for i in range(0, len(todo), CHUNK):
        chunk = todo[i : i + CHUNK]
        refs = {SymbolRef(s.symbol, Market.US): s for s in chunk}
        try:
            got = await yahoo.daily_bars(list(refs), start, end)
        except ProviderError as exc:
            log.warning("Yahoo failed for %d former members: %s", len(chunk), exc)
            got = {}
        for ref, sec in refs.items():
            sec.backfill_checked_at, sec.backfill_tried = now, "yahoo"
            if ref in got and await keep(sec, got[ref], "yahoo"):
                res.from_yahoo += 1
            else:
                if ref in got:
                    res.rejected.append(sec.symbol)
                left.append(sec)
        await db.commit()

    # 2. Tiingo, one at a time, within the monthly budget
    for sec in left:
        if tiingo is None or tiingo_left <= 0:
            res.not_found.append(sec.symbol)
            res.remaining += tiingo is not None  # Tiingo will be tried on a later run
            continue
        tiingo_left -= 1
        ref = SymbolRef(sec.symbol, Market.US)
        try:
            got = await tiingo.daily_bars([ref], start, end)
        except ProviderError as exc:
            log.warning("Tiingo failed for %s: %s", sec.symbol, exc)
            got = {}
        sec.backfill_checked_at, sec.backfill_tried = now, "yahoo,tiingo"
        if ref in got and await keep(sec, got[ref], "tiingo"):
            res.from_tiingo += 1
        else:
            (res.rejected if ref in got else res.not_found).append(sec.symbol)
        await db.commit()
    used = int(tiingo_used or 0) + res.from_tiingo
    res.tiingo_left = max(0, st.backfill_tiingo_monthly - used) if tiingo else 0
    return res


# --- coverage ---------------------------------------------------------------------------


async def membership_and_prices(
    db: AsyncSession, slug: str, start: date, end: date
) -> tuple[dict[int, list[Run]], dict[int, tuple[date, date]], bool]:
    """Every member's runs overlapping [start, end], each member's first and last price bar,
    and whether the membership history has been imported."""
    rows = (
        await db.execute(
            select(
                UniverseMember.security_id,
                UniverseMember.valid_from,
                UniverseMember.valid_to,
                UniverseMember.source,
            )
            .join(UniverseList, UniverseList.id == UniverseMember.list_id)
            .where(
                UniverseList.slug == slug,
                UniverseMember.valid_from <= end,
                or_(UniverseMember.valid_to.is_(None), UniverseMember.valid_to > start),
            )
        )
    ).all()
    members: dict[int, list[Run]] = {}
    history = False
    for sid, a, b, src in rows:
        members.setdefault(sid, []).append((a, b))
        history = history or src == "history"
    spans = (
        await db.execute(
            select(PriceBar.security_id, func.min(PriceBar.date), func.max(PriceBar.date))
            .where(PriceBar.security_id.in_(list(members)))
            .group_by(PriceBar.security_id)
        )
    ).all()
    return members, {sid: (a, b) for sid, a, b in spans}, history


async def load_coverage(
    db: AsyncSession, universe: str, start: date, end: date
) -> dict[str, object] | None:
    """For S&P 500 runs: coverage per year of the index's real members, whether the
    membership history is loaded, and a warning (None for other universes)."""
    if universe not in (LIST, "both"):
        return None
    members, priced, history = await membership_and_prices(db, LIST, start, end)
    years = coverage_by_year(members, priced, start, end)
    return {"history": history, "years": years, "warning": coverage_warning(years, history)}
