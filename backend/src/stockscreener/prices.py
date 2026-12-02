"""Reading price history and deriving dividend-adjusted (total-return) closes."""

from datetime import date

import polars as pl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import PriceBar
from stockscreener.providers.base import BAR_SCHEMA


def with_adjusted_close(bars: pl.DataFrame) -> pl.DataFrame:
    """Add `adj_close`: close adjusted for dividends (prices are already split-adjusted).

    Standard method: each ex-dividend day t scales all earlier closes by
    (1 - dividend_t / close_{t-1}).
    """
    if bars.is_empty():
        return bars.with_columns(pl.lit(None, dtype=pl.Float64).alias("adj_close"))
    df = bars.sort("date")
    prev_close = pl.col("close").shift(1)
    factor = (
        pl.when((pl.col("dividend") > 0) & prev_close.is_not_null() & (prev_close > 0))
        .then(1 - pl.col("dividend") / prev_close)
        .otherwise(1.0)
    )
    df = df.with_columns(factor.alias("_f"))
    # multiplier[i] = product of factors on rows strictly after i
    after = pl.col("_f").reverse().cum_prod().reverse().shift(-1).fill_null(1.0)
    return df.with_columns((pl.col("close") * after).alias("adj_close")).drop("_f")


async def load_bars(
    db: AsyncSession, security_id: int, start: date | None = None, end: date | None = None
) -> pl.DataFrame:
    stmt = select(
        PriceBar.date,
        PriceBar.open,
        PriceBar.high,
        PriceBar.low,
        PriceBar.close,
        PriceBar.volume,
        PriceBar.dividend,
        PriceBar.split_ratio,
    ).where(PriceBar.security_id == security_id)
    if start:
        stmt = stmt.where(PriceBar.date >= start)
    if end:
        stmt = stmt.where(PriceBar.date <= end)
    rows = (await db.execute(stmt.order_by(PriceBar.date))).all()
    if not rows:
        return pl.DataFrame(schema=BAR_SCHEMA)
    return pl.DataFrame([tuple(r) for r in rows], schema=BAR_SCHEMA, orient="row")
