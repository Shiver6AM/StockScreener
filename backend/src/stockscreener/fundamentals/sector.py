"""Valuation vs sector peers (R3): rank each stock's earnings and sales yield against the
other stocks in its sector on the same day.

Pure function; `ingestion/sector_signals.py` feeds it from each stock's point-in-time daily
panel (so a day's rank uses only filings and prices public by that day's close) and stores
the result as the `fundamental.value_vs_sector` signal.
"""

import polars as pl

# Yahoo's sector names -> GICS (the S&P and TSX lists use GICS), so peers aren't split
YAHOO_TO_GICS = {
    "Technology": "Information Technology",
    "Financial Services": "Financials",
    "Healthcare": "Health Care",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Basic Materials": "Materials",
}


def sector_key(sector: str | None) -> str | None:
    if not sector or not sector.strip():
        return None
    s = sector.strip()
    return YAHOO_TO_GICS.get(s, s)


MIN_PEERS = 5  # stocks with a reading in the sector that day, including this one
PANEL_SCHEMA = {
    "security_id": pl.Int64(),
    "sector": pl.String(),
    "date": pl.Date(),
    "pe": pl.Float64(),
    "ps": pl.Float64(),
}
OUT_SCHEMA = {
    "security_id": pl.Int64(),
    "date": pl.Date(),
    "value": pl.Float64(),
    "score": pl.Float64(),
}


def _pct(col: str) -> pl.Expr:
    """0 = most expensive .. 1 = cheapest in its sector that day (null below MIN_PEERS)."""
    by = ["date", "sector"]
    n = pl.col(col).count().over(by)
    rank = pl.col(col).rank("average").over(by)
    return pl.when(pl.col(col).is_not_null() & (n >= MIN_PEERS)).then((rank - 1) / (n - 1))


def panel_rows(security_id: int, sector: str | None, daily: pl.DataFrame) -> pl.DataFrame:
    """One stock's (date, PE, PS) readings in the shape `sector_value_ranks` takes."""
    if daily.is_empty() or "pe" not in daily.columns:
        return pl.DataFrame(schema=PANEL_SCHEMA)
    return daily.select(
        pl.lit(security_id).alias("security_id"),
        pl.lit(sector_key(sector)).alias("sector"),
        "date",
        "pe",
        "ps",
    ).cast(PANEL_SCHEMA)  # type: ignore[arg-type]


def sector_value_ranks(panel: pl.DataFrame) -> pl.DataFrame:
    """`panel`: security_id, sector, date, pe, ps (PANEL_SCHEMA). Earnings yield (1/PE, only
    for profitable companies) and sales yield (1/PS) are ranked within sector and day; the
    reading is their average, the score runs from -1 (most expensive) to +1 (cheapest)."""
    if panel.is_empty():
        return pl.DataFrame(schema=OUT_SCHEMA)
    df = panel.filter(pl.col("sector").is_not_null()).with_columns(
        pl.when(pl.col("pe") > 0).then(1 / pl.col("pe")).alias("ey"),
        pl.when(pl.col("ps") > 0).then(1 / pl.col("ps")).alias("sy"),
    )
    df = df.with_columns(_pct("ey").alias("ey_pct"), _pct("sy").alias("sy_pct"))
    value = pl.mean_horizontal("ey_pct", "sy_pct")
    return (
        df.select("security_id", "date", value.alias("value"))
        .drop_nulls("value")
        .with_columns((2 * pl.col("value") - 1).alias("score"))
        .sort("security_id", "date")
        .cast(OUT_SCHEMA)  # type: ignore[arg-type]
    )
