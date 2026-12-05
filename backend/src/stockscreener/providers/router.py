"""Chooses a price provider per market, falls back on failure, and counts usage."""

import logging
from collections import Counter
from datetime import date

import polars as pl

from stockscreener.config import get_settings
from stockscreener.markets import Market
from stockscreener.providers.base import (
    PriceProvider,
    ProviderError,
    SecurityInfo,
    SymbolNotFoundError,
    SymbolRef,
)
from stockscreener.providers.tiingo import TiingoPriceProvider
from stockscreener.providers.yahoo import YahooPriceProvider

log = logging.getLogger(__name__)


class PriceRouter:
    """Primary provider per market with fallbacks. Usage counters are saved by callers."""

    def __init__(self, chains: dict[Market, list[PriceProvider]]) -> None:
        self.chains = chains
        self.requests: Counter[str] = Counter()
        self.errors: Counter[str] = Counter()

    async def daily_bars(
        self, refs: list[SymbolRef], start: date, end: date
    ) -> tuple[dict[SymbolRef, pl.DataFrame], dict[SymbolRef, str]]:
        """Returns (bars per symbol, provider name used per symbol)."""
        result: dict[SymbolRef, pl.DataFrame] = {}
        used: dict[SymbolRef, str] = {}
        for market in Market:
            pending = [r for r in refs if r.market == market]
            for provider in self.chains.get(market, []):
                if not pending:
                    break
                self.requests[provider.name] += 1
                try:
                    got = await provider.daily_bars(pending, start, end)
                except ProviderError as exc:
                    self.errors[provider.name] += 1
                    log.warning("%s failed for %d symbols: %s", provider.name, len(pending), exc)
                    continue
                for ref, bars in got.items():
                    result[ref] = bars
                    used[ref] = provider.name
                pending = [r for r in pending if r not in got]
        return result, used

    async def lookup(self, ref: SymbolRef) -> SecurityInfo:
        last: Exception | None = None
        for provider in self.chains.get(ref.market, []):
            self.requests[provider.name] += 1
            try:
                return await provider.lookup(ref)
            except SymbolNotFoundError as exc:
                last = exc
            except ProviderError as exc:
                self.errors[provider.name] += 1
                last = exc
        raise SymbolNotFoundError(str(last) if last else f"No provider for {ref.market}")


def default_router() -> PriceRouter:
    settings = get_settings()
    yahoo = YahooPriceProvider()
    us: list[PriceProvider] = [yahoo]
    if (
        settings.tiingo_daily
        and settings.tiingo_api_key
        and settings.tiingo_api_key.get_secret_value()
    ):
        us = [TiingoPriceProvider(settings.tiingo_api_key.get_secret_value()), yahoo]
    return PriceRouter({Market.US: us, Market.TSX: [yahoo]})
