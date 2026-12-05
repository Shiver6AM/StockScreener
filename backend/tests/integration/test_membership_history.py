"""R7: importing past S&P 500 membership and backfilling former members' prices."""

from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import PriceBar, Security, UniverseMember
from stockscreener.ingestion.membership_history import (
    backfill_prices,
    import_history,
    load_coverage,
)
from stockscreener.markets import Market
from stockscreener.providers.base import SymbolRef, UniverseEntry
from stockscreener.providers.index_history import Change
from stockscreener.securities import tracked_securities
from tests.backtest_helpers import walk_bars
from tests.helpers import FakePriceProvider

D = date
TODAY = D(2026, 11, 2)
NOW = datetime(2026, 11, 2, 23, 0, tzinfo=UTC)
FILL = [f"T{i:03d}" for i in range(460)]


def _snap(d: date, extra: str) -> tuple[date, frozenset[str]]:
    return d, frozenset([*FILL, *extra.split()])


class FakeHistory:
    async def snapshots(self) -> list[tuple[date, frozenset[str]]]:
        return [
            _snap(D(2008, 1, 2), "LEH OLDY RUSE Q"),
            _snap(D(2008, 9, 16), "NEWA OLDY RUSE Q"),  # Lehman out
            _snap(D(2010, 6, 1), "NEWA OLDY Q"),  # RUSE out
            _snap(D(2011, 4, 1), "NEWA OLDY"),  # Q (an old company) out
            _snap(D(2013, 12, 23), "NEWA OLDY FB"),
            _snap(D(2022, 6, 9), "NEWA OLDY META"),  # FB became META
        ]

    async def changes(self) -> list[Change]:
        return [
            Change(D(2008, 9, 16), "NEWA", "New A", "LEH", "Lehman Brothers"),
            Change(D(2026, 9, 21), "NEWB", "New B", "OLDY", "Old Y Corp"),
            Change(D(2025, 7, 1), "Q", "Qnew", None, None),  # missing from the snapshots
        ]


class FakeUniverse:
    async def members(self, slug: str) -> list[UniverseEntry]:
        added = {"META": D(2013, 12, 23), "Q": D(2025, 7, 1), "NEWB": D(2026, 9, 21)}
        return [
            UniverseEntry(t, Market.US, t, None, None, None, added.get(t))
            for t in [*FILL, "NEWA", "META", "Q", "NEWB"]
        ]


async def _rows(db: AsyncSession, symbol: str) -> list[tuple[date, date | None, str]]:
    sec = await db.scalar(select(Security).where(Security.symbol == symbol))
    assert sec is not None
    return [
        (m.valid_from, m.valid_to, m.source)
        for m in await db.scalars(
            select(UniverseMember)
            .where(UniverseMember.security_id == sec.id)
            .order_by(UniverseMember.valid_from)
        )
    ]


async def test_import_and_backfill(db: AsyncSession) -> None:
    r = await import_history(db, FakeHistory(), FakeUniverse(), today=TODAY)
    assert r.renamed == {"FB": "META"} and r.former_members == 3  # LEH, OLDY, RUSE
    assert await db.scalar(select(func.count()).where(Security.symbol == "FB")) == 0
    leh = await db.scalar(select(Security).where(Security.symbol == "LEH"))
    assert leh is not None and leh.name == "Lehman Brothers"
    assert await _rows(db, "LEH") == [(D(2008, 1, 2), D(2008, 9, 16), "history")]
    assert await _rows(db, "OLDY") == [(D(2008, 1, 2), D(2026, 9, 21), "history")]
    assert await _rows(db, "META") == [(D(2013, 12, 23), None, "sync")]
    # Q: the old company's run, then today's company (ticker reused)
    assert await _rows(db, "Q") == [
        (D(2008, 1, 2), D(2011, 4, 1), "history"),
        (D(2025, 7, 1), None, "sync"),
    ]
    assert (await _rows(db, "T000"))[0][:2] == (D(2008, 1, 2), None)  # since before 2008
    # importing again changes nothing
    n = await db.scalar(select(func.count()).select_from(UniverseMember))
    await import_history(db, FakeHistory(), FakeUniverse(), today=TODAY)
    assert await db.scalar(select(func.count()).select_from(UniverseMember)) == n
    # the daily jobs still track only today's members
    tracked = {s.symbol for s in await tracked_securities(db)}
    assert {"LEH", "OLDY", "RUSE"}.isdisjoint(tracked) and {"META", "Q"} <= tracked

    def ref(s: str) -> SymbolRef:
        return SymbolRef(s, Market.US)

    yahoo = FakePriceProvider(
        {
            ref("OLDY"): walk_bars(Market.US, D(2005, 1, 3), D(2026, 10, 30), seed=1),
            # the ticker now belongs to another company, listed long after RUSE left
            ref("RUSE"): walk_bars(Market.US, D(2020, 1, 2), D(2026, 10, 30), seed=2),
        },
        "yahoo",
    )
    tiingo = FakePriceProvider(
        {ref("LEH"): walk_bars(Market.US, D(2005, 1, 3), D(2008, 9, 12), seed=3)}, "tiingo"
    )
    no_key = await backfill_prices(db, yahoo, None, now=NOW)
    assert no_key.from_yahoo == 1 and no_key.from_tiingo == 0
    assert "RUSE" in no_key.rejected and "LEH" in no_key.not_found
    # with a Tiingo key, only what Yahoo lacked is asked for
    res = await backfill_prices(db, yahoo, tiingo, now=NOW)
    assert res.from_tiingo == 1 and res.from_yahoo == 0
    assert {r.symbol for c in tiingo.calls for r in c[0]} == {"LEH", "RUSE"}
    await db.refresh(leh)
    assert leh.delisted_on == D(2008, 9, 12) and leh.backfill_tried == "yahoo,tiingo"
    ruse = await db.scalar(select(Security).where(Security.symbol == "RUSE"))
    assert ruse is not None
    assert await db.scalar(select(func.count()).where(PriceBar.security_id == ruse.id)) == 0
    again = await backfill_prices(db, yahoo, tiingo, now=NOW)
    assert again.candidates == 0

    cov = await load_coverage(db, "sp500", D(2009, 1, 1), D(2009, 12, 31))
    assert cov is not None and cov["history"]
    years = cov["years"]
    assert isinstance(years, list)
    # 460 + NEWA + OLDY + RUSE (to June 2010) + the old Q; only OLDY has prices here
    assert years[0] == {"year": 2009, "members": 464, "with_prices": 1, "coverage": 0.002}
    assert cov["warning"]
    assert await load_coverage(db, "tsx60", D(2009, 1, 1), D(2009, 12, 31)) is None
