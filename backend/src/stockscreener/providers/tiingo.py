"""Tiingo daily prices (US). Used only when TIINGO_API_KEY is set (free tier, needs a key)."""

from datetime import date
from typing import Any

import httpx
import polars as pl

from stockscreener.markets import Market
from stockscreener.providers.base import (
    BAR_SCHEMA,
    USER_AGENT,
    ProviderError,
    RateLimiter,
    SecurityInfo,
    SymbolNotFoundError,
    SymbolRef,
    with_retries,
)

BASE_URL = "https://api.tiingo.com"


def split_adjust(raw: pl.DataFrame) -> pl.DataFrame:
    """Turn raw (unadjusted) prices + splitFactor into split-adjusted BAR_SCHEMA prices.

    A split on day t divides all *earlier* prices (and dividends) by its ratio, and
    multiplies earlier volume by it.
    """
    df = raw.sort("date")
    # factor[i] = product of split ratios strictly after row i
    after = pl.col("split_ratio").reverse().cum_prod().reverse().shift(-1).fill_null(1.0)
    df = df.with_columns(after.alias("_f"))
    return df.select(
        "date",
        (pl.col("open") / pl.col("_f")).alias("open"),
        (pl.col("high") / pl.col("_f")).alias("high"),
        (pl.col("low") / pl.col("_f")).alias("low"),
        (pl.col("close") / pl.col("_f")).alias("close"),
        (pl.col("volume") * pl.col("_f")).round(0).cast(pl.Int64).alias("volume"),
        (pl.col("dividend") / pl.col("_f")).alias("dividend"),
        "split_ratio",
    ).cast(BAR_SCHEMA)  # type: ignore[arg-type]


def parse_prices(rows: list[dict[str, Any]]) -> pl.DataFrame:
    if not rows:
        return pl.DataFrame(schema=BAR_SCHEMA)
    raw = pl.DataFrame(
        {
            "date": [r["date"][:10] for r in rows],
            "open": [float(r["open"]) for r in rows],
            "high": [float(r["high"]) for r in rows],
            "low": [float(r["low"]) for r in rows],
            "close": [float(r["close"]) for r in rows],
            "volume": [int(r.get("volume") or 0) for r in rows],
            "dividend": [float(r.get("divCash") or 0.0) for r in rows],
            "split_ratio": [float(r.get("splitFactor") or 1.0) for r in rows],
        }
    ).with_columns(pl.col("date").str.to_date())
    return split_adjust(raw)


class TiingoPriceProvider:
    name = "tiingo"

    def __init__(self, api_key: str, min_interval: float = 1.5) -> None:
        self._key = api_key
        self._limiter = RateLimiter(min_interval)

    def supports(self, market: Market) -> bool:
        return market == Market.US

    def _ticker(self, ref: SymbolRef) -> str:
        return ref.symbol.replace(".", "-").lower()

    async def _get(self, path: str, params: dict[str, str]) -> Any:
        async def call() -> Any:
            await self._limiter.wait()
            async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT}) as c:
                r = await c.get(
                    BASE_URL + path, params=params, headers={"Authorization": f"Token {self._key}"}
                )
                if r.status_code == 404:
                    raise SymbolNotFoundError(path)
                r.raise_for_status()
                return r.json()

        return await with_retries(call, what=f"Tiingo {path}")

    async def daily_bars(
        self, refs: list[SymbolRef], start: date, end: date
    ) -> dict[SymbolRef, pl.DataFrame]:
        out: dict[SymbolRef, pl.DataFrame] = {}
        for ref in refs:
            try:
                rows = await self._get(
                    f"/tiingo/daily/{self._ticker(ref)}/prices",
                    {"startDate": start.isoformat(), "endDate": end.isoformat()},
                )
            except SymbolNotFoundError:
                continue
            if not isinstance(rows, list):
                raise ProviderError(f"Unexpected Tiingo response for {ref.symbol}")
            bars = parse_prices(rows)
            if bars.height:
                out[ref] = bars
        return out

    async def lookup(self, ref: SymbolRef) -> SecurityInfo:
        meta = await self._get(f"/tiingo/daily/{self._ticker(ref)}", {})
        return SecurityInfo(
            symbol=ref.symbol,
            market=ref.market,
            name=str(meta.get("name") or ref.symbol),
            currency="USD",
        )
