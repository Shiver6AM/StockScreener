"""Shared test helpers: fixture loading and a fake price provider."""

import math
from datetime import date
from pathlib import Path

import pandas as pd
import polars as pl

from stockscreener.markets import Market, sessions
from stockscreener.providers.base import (
    BAR_SCHEMA,
    SecurityInfo,
    SymbolNotFoundError,
    SymbolRef,
)
from stockscreener.providers.yahoo import frame_from_yf

FIXTURES = Path(__file__).parent / "fixtures"


def yf_fixture(name: str) -> pd.DataFrame:
    """Recorded yfinance frames: AAPL, SPY, RY_TO (2019-2021)."""
    return pd.read_csv(FIXTURES / f"yf_{name}_2019_2021.csv", index_col=0, parse_dates=True)


def fixture_bars(name: str) -> pl.DataFrame:
    return frame_from_yf(yf_fixture(name))


def synthetic_bars(
    market: Market, start: date, end: date, prices: list[float] | None = None, volume: int = 1000
) -> pl.DataFrame:
    days = sessions(market, start, end)
    closes = prices or [100 + 10 * math.sin(i / 15) + i * 0.05 for i in range(len(days))]
    days = days[: len(closes)]
    return pl.DataFrame(
        {
            "date": days,
            "open": [c * 0.995 for c in closes],
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [volume] * len(days),
            "dividend": [0.0] * len(days),
            "split_ratio": [1.0] * len(days),
        },
        schema=BAR_SCHEMA,
    )


class FakePriceProvider:
    """Serves preset bars; records calls. Supports both markets."""

    def __init__(self, data: dict[SymbolRef, pl.DataFrame], name: str = "fake") -> None:
        self.data = data
        self.name = name
        self.calls: list[tuple[list[SymbolRef], date, date]] = []

    def supports(self, market: Market) -> bool:
        return True

    async def daily_bars(
        self, refs: list[SymbolRef], start: date, end: date
    ) -> dict[SymbolRef, pl.DataFrame]:
        self.calls.append((refs, start, end))
        out = {}
        for r in refs:
            if r in self.data:
                bars = self.data[r].filter(pl.col("date").is_between(start, end))
                if bars.height:
                    out[r] = bars
        return out

    async def lookup(self, ref: SymbolRef) -> SecurityInfo:
        if ref not in self.data:
            raise SymbolNotFoundError(ref.symbol)
        return SecurityInfo(ref.symbol, ref.market, f"{ref.symbol} Inc.", "USD")
