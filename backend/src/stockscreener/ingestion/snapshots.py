"""Daily analyst snapshots (R1): estimates, revisions, recommendations, price targets and
short interest. Yahoo only shows today's values, so every day not collected is lost for
research. Rows are keyed by the market-local date and stamped with `fetched_at`, which is when
the values became known to the app (use it, not the date, for point-in-time reads).
"""

import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import AnalystSnapshot as AnalystRow
from stockscreener.db.models import EstimateSnapshot, Security
from stockscreener.markets import MARKETS, Market, display_symbol
from stockscreener.providers.base import ProviderError
from stockscreener.providers.yahoo_fundamentals import AnalystSnapshot

log = logging.getLogger(__name__)


class SnapshotSource(Protocol):
    name: str

    async def analyst_snapshot(self, symbol: str, market: Market) -> AnalystSnapshot: ...


@dataclass
class SnapshotReport:
    securities: int = 0
    stored: int = 0
    with_estimates: int = 0
    with_short_interest: int = 0
    empty: list[str] = field(default_factory=list)  # Yahoo returned nothing
    warnings: list[str] = field(default_factory=list)


async def store_snapshot(
    db: AsyncSession, sec: Security, snap: AnalystSnapshot, fetched_at: datetime, source: str
) -> None:
    """Write (or replace, if run twice on the same day) one security's snapshot."""
    day = fetched_at.astimezone(MARKETS[Market(sec.market)].timezone).date()
    values = {k: v for k, v in asdict(snap).items() if k != "estimates"}
    row = {
        "security_id": sec.id,
        "snapshot_date": day,
        "fetched_at": fetched_at,
        "source": source,
        **values,
    }
    stmt = insert(AnalystRow).values(row)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["security_id", "snapshot_date"],
            set_={k: stmt.excluded[k] for k in row if k not in ("security_id", "snapshot_date")},
        )
    )
    await db.execute(
        delete(EstimateSnapshot).where(
            EstimateSnapshot.security_id == sec.id, EstimateSnapshot.snapshot_date == day
        )
    )
    if snap.estimates:
        await db.execute(
            insert(EstimateSnapshot).values(
                [
                    {
                        "security_id": sec.id,
                        "snapshot_date": day,
                        "fetched_at": fetched_at,
                        **asdict(e),
                    }
                    for e in snap.estimates
                ]
            )
        )


async def collect_snapshots(
    db: AsyncSession,
    source: SnapshotSource,
    securities: list[Security],
    now: datetime | None = None,
) -> SnapshotReport:
    report = SnapshotReport(securities=len(securities))
    for sec in securities:
        label = display_symbol(sec.symbol, sec.market)
        try:
            snap = await source.analyst_snapshot(sec.symbol, Market(sec.market))
        except ProviderError as exc:
            report.warnings.append(f"{label}: {exc}")
            continue
        if snap.is_empty():
            # ETFs and thinly covered stocks have no analyst data; a blocked request looks
            # the same, so nothing is stored rather than a row of blanks.
            report.empty.append(label)
            continue
        await store_snapshot(db, sec, snap, now or datetime.now(UTC), source.name)
        await db.commit()
        report.stored += 1
        report.with_estimates += bool(snap.estimates)
        report.with_short_interest += snap.shares_short is not None
    return report
