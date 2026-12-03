"""Provider interfaces and shared plumbing (rate limiting, retries, bar schema)."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import httpx
import polars as pl

from stockscreener.markets import Market

log = logging.getLogger(__name__)

# Daily bars as returned by every PriceProvider. Prices are split-adjusted (not dividend-
# adjusted); `dividend` is the split-adjusted cash dividend with its ex-date on that row;
# `split_ratio` is new shares per old share on its ex-date (1.0 = no split).
BAR_SCHEMA: dict[str, pl.DataType] = {
    "date": pl.Date(),
    "open": pl.Float64(),
    "high": pl.Float64(),
    "low": pl.Float64(),
    "close": pl.Float64(),
    "volume": pl.Int64(),
    "dividend": pl.Float64(),
    "split_ratio": pl.Float64(),
}


def empty_bars() -> pl.DataFrame:
    return pl.DataFrame(schema=BAR_SCHEMA)


class ProviderError(Exception):
    """A provider failed (network, bad response, quota)."""


class SymbolNotFoundError(ProviderError):
    """The provider doesn't know this symbol."""


@dataclass(frozen=True)
class SymbolRef:
    symbol: str  # canonical, without market suffix (e.g. BRK.B, RY)
    market: Market


@dataclass(frozen=True)
class SecurityInfo:
    symbol: str
    market: Market
    name: str
    currency: str
    sector: str | None = None
    industry: str | None = None


@dataclass(frozen=True)
class UniverseEntry:
    symbol: str
    market: Market
    name: str
    sector: str | None
    industry: str | None
    cik: str | None
    added_on: date | None


class PriceProvider(Protocol):
    name: str

    def supports(self, market: Market) -> bool: ...

    async def daily_bars(
        self, refs: list[SymbolRef], start: date, end: date
    ) -> dict[SymbolRef, pl.DataFrame]:
        """Bars in [start, end] per symbol (BAR_SCHEMA). Missing symbols are omitted."""
        ...

    async def lookup(self, ref: SymbolRef) -> SecurityInfo:
        """Basic details for a symbol. Raises SymbolNotFoundError."""
        ...


class FxProvider(Protocol):
    name: str

    async def usd_cad(self, start: date, end: date) -> pl.DataFrame:
        """Columns: date (Date), rate (Float64) = CAD per 1 USD."""
        ...

    async def usd_cad_noon(self, start: date, end: date) -> pl.DataFrame:
        """Legacy noon rate for the years before the main series (same columns)."""
        ...


class UniverseProvider(Protocol):
    name: str

    async def members(self, list_slug: str) -> list[UniverseEntry]: ...


class RateLimiter:
    """Ensures at least `min_interval` seconds between calls (per provider instance)."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.min_interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


async def with_retries[T](
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int = 4,
    base_delay: float = 2.0,
    what: str = "request",
) -> T:
    """Retry transient failures (network errors, 429/5xx) with exponential backoff + jitter."""
    for attempt in range(1, attempts + 1):
        try:
            return await fn()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in RETRYABLE_STATUS or attempt == attempts:
                raise ProviderError(f"{what} failed: HTTP {exc.response.status_code}") from exc
            retry_after = exc.response.headers.get("retry-after", "")
            delay = float(retry_after) if retry_after.isdigit() else base_delay * 2 ** (attempt - 1)
        except (httpx.TransportError, TimeoutError) as exc:
            if attempt == attempts:
                raise ProviderError(f"{what} failed: {exc}") from exc
            delay = base_delay * 2 ** (attempt - 1)
        delay = min(delay, 120) * (1 + random.random() * 0.25)  # noqa: S311 (jitter, not crypto)
        log.warning("%s failed (attempt %d/%d); retrying in %.0fs", what, attempt, attempts, delay)
        await asyncio.sleep(delay)
    raise AssertionError("unreachable")


USER_AGENT = "StockScreener/0.1 (personal non-commercial research tool)"
