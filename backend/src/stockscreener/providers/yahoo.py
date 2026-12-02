"""Yahoo Finance prices via `yfinance` (unofficial; covers US and TSX).

yfinance is unofficial and can break or be throttled, so requests are batched, spaced out
and retried, and the rest of the app only depends on the PriceProvider interface.
"""

import asyncio
import logging
from datetime import date, timedelta
from typing import Any

import pandas as pd
import polars as pl
import yfinance as yf

from stockscreener.markets import MARKETS, Market, yahoo_symbol
from stockscreener.providers.base import (
    BAR_SCHEMA,
    ProviderError,
    RateLimiter,
    SecurityInfo,
    SymbolNotFoundError,
    SymbolRef,
)

log = logging.getLogger(__name__)

BATCH_SIZE = 40


def frame_from_yf(df: pd.DataFrame) -> pl.DataFrame:
    """Convert one ticker's yfinance frame (auto_adjust=False, actions=True) to BAR_SCHEMA.

    yfinance's Close/Open/High/Low are split-adjusted; Adj Close (ignored) also adjusts for
    dividends, which we compute ourselves from `dividend`.
    """
    if df is None or df.empty:
        return pl.DataFrame(schema=BAR_SCHEMA)
    needed = ["Open", "High", "Low", "Close", "Volume"]
    if any(c not in df.columns for c in needed):
        raise ProviderError(f"Unexpected yfinance columns: {list(df.columns)}")
    n = len(df)

    def col(name: str, default: float = 0.0) -> list[float]:
        if name not in df.columns:
            return [default] * n
        return [float(x) for x in df[name].astype(float).fillna(default).to_numpy()]

    frame = pl.DataFrame(
        {
            "date": list(pd.to_datetime(df.index).date),
            "open": [float(x) for x in df["Open"].astype(float).to_numpy()],
            "high": [float(x) for x in df["High"].astype(float).to_numpy()],
            "low": [float(x) for x in df["Low"].astype(float).to_numpy()],
            "close": [float(x) for x in df["Close"].astype(float).to_numpy()],
            "volume": [int(x) for x in df["Volume"].fillna(0).astype("int64").to_numpy()],
            "dividend": col("Dividends"),
            "split_ratio": col("Stock Splits"),
        },
        nan_to_null=True,
    ).with_columns(
        # yfinance uses 0 for "no split"; we use 1.0
        pl.when(pl.col("split_ratio") > 0).then(pl.col("split_ratio")).otherwise(1.0)
    )
    return (
        frame.drop_nulls(["close"])
        .cast(BAR_SCHEMA)  # type: ignore[arg-type]
        .unique("date", keep="last")
        .sort("date")
    )


def split_download(df: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Split a multi-ticker yf.download(group_by='ticker') frame into per-ticker frames."""
    result: dict[str, pd.DataFrame] = {}
    if df is None or df.empty:
        return result
    if isinstance(df.columns, pd.MultiIndex):
        level0 = set(df.columns.get_level_values(0))
        for t in tickers:
            if t in level0:
                sub: pd.DataFrame = df[t].dropna(how="all")  # type: ignore[assignment]
                if not sub.empty:
                    result[t] = sub
    elif len(tickers) == 1:
        result[tickers[0]] = df.dropna(how="all")
    return result


class YahooPriceProvider:
    name = "yahoo"

    def __init__(self, min_interval: float = 2.0) -> None:
        self._limiter = RateLimiter(min_interval)

    def supports(self, market: Market) -> bool:
        return market in (Market.US, Market.TSX)

    async def daily_bars(
        self, refs: list[SymbolRef], start: date, end: date
    ) -> dict[SymbolRef, pl.DataFrame]:
        by_ticker = {yahoo_symbol(r.symbol, r.market): r for r in refs}
        tickers = list(by_ticker)
        out: dict[SymbolRef, pl.DataFrame] = {}
        for i in range(0, len(tickers), BATCH_SIZE):
            batch = tickers[i : i + BATCH_SIZE]
            raw = await self._download(batch, start, end)
            for ticker, frame in split_download(raw, batch).items():
                bars = frame_from_yf(frame).filter(pl.col("date").is_between(start, end))
                if bars.height:
                    out[by_ticker[ticker]] = bars
        return out

    async def _download(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            await self._limiter.wait()
            try:
                return await asyncio.to_thread(
                    yf.download,
                    tickers,
                    start=start.isoformat(),
                    end=(end + timedelta(days=1)).isoformat(),  # yfinance end is exclusive
                    auto_adjust=False,
                    actions=True,
                    group_by="ticker",
                    progress=False,
                    threads=False,
                )
            except Exception as exc:  # yfinance raises many exception types
                last_exc = exc
                log.warning("yfinance download failed (attempt %d): %s", attempt, exc)
                await asyncio.sleep(5 * attempt)
        raise ProviderError(f"yfinance download failed: {last_exc}")

    async def lookup(self, ref: SymbolRef) -> SecurityInfo:
        ticker = yahoo_symbol(ref.symbol, ref.market)
        await self._limiter.wait()
        try:
            info: dict[str, Any] = await asyncio.to_thread(lambda: yf.Ticker(ticker).get_info())
        except Exception as exc:
            info = {}
            log.info("yfinance info failed for %s: %s", ticker, exc)
        name = info.get("longName") or info.get("shortName")
        if not name:
            # Some valid tickers have no info; confirm with a short price request instead.
            bars = await self.daily_bars([ref], date.today() - timedelta(days=10), date.today())
            if ref not in bars:
                raise SymbolNotFoundError(f"Yahoo doesn't recognise {ticker}.")
            name = ticker
        currency = str(info.get("currency") or MARKETS[ref.market].currency).upper()
        return SecurityInfo(
            symbol=ref.symbol,
            market=ref.market,
            name=str(name),
            currency=currency,
            sector=info.get("sector"),
            industry=info.get("industry"),
        )
