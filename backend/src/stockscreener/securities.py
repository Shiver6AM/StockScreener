"""Finding and creating securities, and choosing which ones the daily jobs cover."""

from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import Security, UniverseList, UniverseMember, WatchlistItem
from stockscreener.markets import MARKETS, Market, parse_symbol
from stockscreener.providers.base import SymbolNotFoundError, SymbolRef
from stockscreener.providers.router import PriceRouter

TRACKED_LISTS = ("sp500", "tsx60", "tsxcomp", "benchmarks")


async def find_security(db: AsyncSession, text: str) -> Security | None:
    symbol, market = parse_symbol(text)
    return await db.scalar(
        select(Security).where(Security.symbol == symbol, Security.market == market.value)
    )


async def resolve_security(db: AsyncSession, router: PriceRouter, text: str) -> Security:
    """Return the security for user input, creating it (after checking with a data provider)
    if it isn't known yet. Raises SymbolError / SymbolNotFoundError."""
    existing = await find_security(db, text)
    if existing is not None:
        return existing
    symbol, market = parse_symbol(text)
    info = await router.lookup(SymbolRef(symbol, market))
    if info.currency and info.currency != MARKETS[market].currency:
        # e.g. a USD-quoted TSX listing; keep what the provider says.
        pass
    sec = Security(
        symbol=symbol,
        market=market.value,
        currency=info.currency or MARKETS[market].currency,
        country=MARKETS[market].country,
        name=info.name,
        sector=info.sector,
        industry=info.industry,
    )
    db.add(sec)
    await db.commit()
    await db.refresh(sec)
    return sec


async def tracked_securities(db: AsyncSession, market: Market | None = None) -> list[Security]:
    """Securities the daily jobs cover: current members of tracked lists + any watchlist item."""
    today = datetime.now(UTC).date()
    in_lists = (
        select(UniverseMember.security_id)
        .join(UniverseList, UniverseList.id == UniverseMember.list_id)
        .where(
            UniverseList.slug.in_(TRACKED_LISTS),
            or_(UniverseMember.valid_to.is_(None), UniverseMember.valid_to > today),
        )
    )
    in_watchlists = select(WatchlistItem.security_id)
    stmt = select(Security).where(
        Security.is_active.is_(True),
        or_(Security.id.in_(in_lists), Security.id.in_(in_watchlists)),
    )
    if market is not None:
        stmt = stmt.where(Security.market == market.value)
    return list((await db.scalars(stmt.order_by(Security.market, Security.symbol))).all())


__all__ = ["SymbolNotFoundError", "find_security", "resolve_security", "tracked_securities"]
