"""Paper trading reads the bad-market state from the stored index prices up to the day."""

from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.config import StrategyConfig
from stockscreener.db.models import PriceBar, Security
from stockscreener.markets import Market, sessions
from stockscreener.paper.service import market_regimes


async def test_market_regimes_from_index_prices(db: AsyncSession) -> None:
    spy = Security(symbol="SPY", market="US", currency="USD", country="US", name="SPY")
    db.add(spy)
    await db.flush()
    days = sessions(Market.US, date(2026, 1, 2), date(2026, 3, 31))
    for i, d in enumerate(days):
        c = 100.0 if i < 30 else 90.0
        db.add(
            PriceBar(
                security_id=spy.id, date=d, open=c, high=c, low=c, close=c, volume=1, source="t"
            )
        )
    await db.commit()
    rules = StrategyConfig(market_filter_days=20)
    turned = await market_regimes(db, rules, {"US", "TSX"}, days[30])
    assert turned["US"].bad and turned["US"].turned
    assert "TSX" not in turned  # no XIU prices: the rule stays off there
    later = await market_regimes(db, rules, {"US"}, days[35])
    assert later["US"].bad and not later["US"].turned
    before = await market_regimes(db, rules, {"US"}, days[29])
    assert not before["US"].bad
    assert await market_regimes(db, StrategyConfig(), {"US"}, days[30]) == {}
    # a day the index didn't trade (weekend): no state
    assert await market_regimes(db, rules, {"US"}, date(2026, 2, 14)) == {}
