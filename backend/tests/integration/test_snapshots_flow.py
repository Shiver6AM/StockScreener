"""R1: daily analyst snapshots stored per market-local day, replaced on a same-day re-run."""

from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import AnalystSnapshot as AnalystRow
from stockscreener.db.models import EstimateSnapshot
from stockscreener.ingestion.snapshots import collect_snapshots
from stockscreener.ingestion.universes import apply_membership
from stockscreener.markets import Market
from stockscreener.providers.base import ProviderError, UniverseEntry
from stockscreener.providers.yahoo_fundamentals import AnalystSnapshot, EstimateRow
from stockscreener.securities import tracked_securities


class FakeSource:
    name = "yahoo"

    def __init__(self) -> None:
        self.eps = 6.8

    async def analyst_snapshot(self, symbol: str, market: Market) -> AnalystSnapshot:
        if symbol == "ERR":
            raise ProviderError("timeout")
        if symbol == "ETF":
            return AnalystSnapshot(estimates=[])
        rows = [
            EstimateRow("0q", eps_avg=1.5, eps_current=1.5, eps_90d_ago=1.4, up_30d=5),
            EstimateRow("0y", eps_avg=self.eps, eps_current=self.eps, eps_7d_ago=6.7),
        ]
        return AnalystSnapshot(
            estimates=rows,
            strong_buy=7,
            buy=21,
            hold=14,
            analysts=41,
            target_mean=250.5,
            quote_currency="USD" if market == Market.US else "CAD",
            shares_short=1.2e8 if market == Market.US else None,
            short_date=date(2025, 11, 14) if market == Market.US else None,
        )


def _entry(sym: str, market: Market = Market.US) -> UniverseEntry:
    return UniverseEntry(sym, market, f"{sym} Corp", "Tech", None, None, None)


async def test_snapshots_are_stored_and_replaced_same_day(db: AsyncSession) -> None:
    await apply_membership(db, "sp500", [_entry("AAA"), _entry("ETF"), _entry("ERR")])
    await apply_membership(db, "tsx60", [_entry("RY", Market.TSX)])
    secs = await tracked_securities(db)
    src = FakeSource()
    # 22:30 Toronto on Wed Dec 2, 2026 = 03:30 UTC on Dec 3: stored under the local date
    t1 = datetime(2026, 12, 3, 3, 30, tzinfo=UTC)
    report = await collect_snapshots(db, src, secs, now=t1)
    assert (report.stored, report.with_estimates, report.with_short_interest) == (2, 2, 1)
    assert report.empty == ["ETF"]
    assert report.warnings == ["ERR: timeout"]
    rows = (await db.scalars(select(AnalystRow).order_by(AnalystRow.security_id))).all()
    assert {r.snapshot_date for r in rows} == {date(2026, 12, 2)}
    assert {r.fetched_at for r in rows} == {t1}
    assert {(r.quote_currency, r.shares_short) for r in rows} == {("USD", 1.2e8), ("CAD", None)}
    assert await db.scalar(select(func.count()).select_from(EstimateSnapshot)) == 4

    # Re-run the same evening with a revised estimate: replaced, not duplicated
    src.eps = 6.9
    t2 = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
    await collect_snapshots(db, src, secs, now=t2)
    assert await db.scalar(select(func.count()).select_from(AnalystRow)) == 2
    assert await db.scalar(select(func.count()).select_from(EstimateSnapshot)) == 4
    fy = (await db.scalars(select(EstimateSnapshot).where(EstimateSnapshot.period == "0y"))).all()
    assert {(e.eps_avg, e.fetched_at) for e in fy} == {(6.9, t2)}

    # Next day: a new row per security, history kept
    await collect_snapshots(db, src, secs, now=datetime(2026, 12, 4, 3, 30, tzinfo=UTC))
    assert await db.scalar(select(func.count()).select_from(AnalystRow)) == 4
    assert await db.scalar(select(func.count()).select_from(EstimateSnapshot)) == 8
