from datetime import date

import polars as pl

from stockscreener.ingestion.prices import IngestReport, clean_bars, needs_full_refetch
from stockscreener.markets import Market

from ..helpers import synthetic_bars


def test_clean_bars_drops_invalid_rows() -> None:
    bars = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 1, 31))
    bad = bars.with_columns(
        pl.when(pl.col("date") == date(2024, 1, 10))
        .then(-1.0)
        .otherwise(pl.col("close"))
        .alias("close")
    )
    report = IngestReport()
    cleaned = clean_bars(bad, "TEST", report)
    assert cleaned.height == bars.height - 1
    assert any("dropped 1" in w for w in report.warnings)


def _series() -> tuple[pl.DataFrame, pl.DataFrame]:
    """Stored history up to Jan 31 and a fetch overlapping it, cut from one series."""
    full = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 2, 9))
    stored = full.filter(pl.col("date") <= date(2024, 1, 31))
    fetched = full.filter(pl.col("date") >= date(2024, 1, 24))
    return stored, fetched


def test_full_refetch_on_new_split() -> None:
    stored, fetched = _series()
    last = date(2024, 1, 31)
    assert not needs_full_refetch(stored, fetched, last)
    with_split = fetched.with_columns(
        pl.when(pl.col("date") == date(2024, 2, 5)).then(2.0).otherwise(1.0).alias("split_ratio")
    )
    assert needs_full_refetch(stored, with_split, last)


def test_full_refetch_on_revised_history() -> None:
    stored, fetched = _series()
    revised = fetched.with_columns(pl.col("close") * 0.9)
    assert needs_full_refetch(stored, revised, date(2024, 1, 31))
