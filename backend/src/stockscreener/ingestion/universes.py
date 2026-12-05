"""Index membership lists (S&P 500, S&P/TSX 60, S&P/TSX Composite) and benchmark ETFs."""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import Security, UniverseList, UniverseMember
from stockscreener.markets import MARKETS, Market
from stockscreener.providers.base import UniverseEntry, UniverseProvider

log = logging.getLogger(__name__)

LISTS = {
    "sp500": ("S&P 500", "Large-cap US stocks. Source: Wikipedia."),
    "tsx60": ("S&P/TSX 60", "Large-cap Canadian stocks. Source: Wikipedia."),
    "tsxcomp": (
        "S&P/TSX Composite",
        "About 220 large and mid-size Canadian stocks (includes the TSX 60). Source: Wikipedia.",
    ),
    "benchmarks": ("Benchmarks", "Market benchmark ETFs used for relative strength."),
}

BENCHMARKS = [
    UniverseEntry("SPY", Market.US, "SPDR S&P 500 ETF Trust", None, None, None, None),
    UniverseEntry("XIU", Market.TSX, "iShares S&P/TSX 60 Index ETF", None, None, None, None),
]


@dataclass
class SyncResult:
    list_slug: str
    members: int
    added: int
    removed: int


async def get_or_create_list(db: AsyncSession, slug: str) -> UniverseList:
    ul = await db.scalar(select(UniverseList).where(UniverseList.slug == slug))
    if ul is None:
        name, desc = LISTS[slug]
        ul = UniverseList(slug=slug, name=name, description=desc)
        db.add(ul)
        await db.flush()
    return ul


async def upsert_security(db: AsyncSession, e: UniverseEntry) -> Security:
    sec = await db.scalar(
        select(Security).where(Security.symbol == e.symbol, Security.market == e.market.value)
    )
    info = MARKETS[e.market]
    if sec is None:
        sec = Security(
            symbol=e.symbol,
            market=e.market.value,
            currency=info.currency,
            country=info.country,
            name=e.name,
        )
        db.add(sec)
    sec.name = e.name or sec.name
    sec.sector = e.sector or sec.sector
    sec.industry = e.industry or sec.industry
    sec.cik = e.cik or sec.cik
    await db.flush()
    return sec


async def apply_membership(
    db: AsyncSession, slug: str, entries: list[UniverseEntry], today: date | None = None
) -> SyncResult:
    """Make the list's open memberships match `entries`. Members that disappear are closed
    (valid_to = today), not deleted, so history is kept."""
    today = today or datetime.now(UTC).date()
    ul = await get_or_create_list(db, slug)
    current = {
        m.security_id: m
        for m in await db.scalars(
            select(UniverseMember).where(
                UniverseMember.list_id == ul.id, UniverseMember.valid_to.is_(None)
            )
        )
    }
    seen: set[int] = set()
    added = 0
    for e in entries:
        sec = await upsert_security(db, e)
        seen.add(sec.id)
        if sec.id not in current:
            db.add(
                UniverseMember(
                    list_id=ul.id,
                    security_id=sec.id,
                    # The first sync uses the published "date added" where available.
                    valid_from=e.added_on if (e.added_on and not current) else today,
                )
            )
            added += 1
    removed = 0
    for sec_id, member in current.items():
        if sec_id not in seen:
            member.valid_to = today
            removed += 1
    await db.commit()
    return SyncResult(slug, len(seen), added, removed)


async def sync_universe(
    db: AsyncSession, provider: UniverseProvider, slug: str, min_expected: int
) -> SyncResult:
    entries = await provider.members(slug)
    if len(entries) < min_expected:
        # A broken page/parse shouldn't wipe out the list.
        raise ValueError(f"{slug}: only {len(entries)} members parsed (expected {min_expected}+)")
    return await apply_membership(db, slug, entries)


async def ensure_benchmarks(db: AsyncSession) -> None:
    await apply_membership(db, "benchmarks", BENCHMARKS)
