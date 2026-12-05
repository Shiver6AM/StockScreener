"""Finding a stock by name or ticker (Yahoo Finance search via `yfinance`, unofficial).

Only listings the app supports are returned: US exchanges (NYSE, Nasdaq, NYSE American,
NYSE Arca, Cboe) and the Toronto Stock Exchange; stocks and ETFs only. OTC listings,
foreign exchanges, futures, funds and indices are dropped.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import yfinance as yf

from stockscreener.markets import Market, SymbolError, parse_symbol
from stockscreener.providers.base import ProviderError, RateLimiter

log = logging.getLogger(__name__)

# Yahoo exchange codes -> market
EXCHANGES = {
    "NMS": Market.US,  # Nasdaq Global Select
    "NGM": Market.US,  # Nasdaq Global Market
    "NCM": Market.US,  # Nasdaq Capital Market
    "NAS": Market.US,
    "NYQ": Market.US,  # NYSE
    "NYS": Market.US,
    "ASE": Market.US,  # NYSE American
    "PCX": Market.US,  # NYSE Arca
    "BTS": Market.US,  # Cboe BZX
    "TOR": Market.TSX,  # Toronto
}
KINDS = {"EQUITY": "stock", "ETF": "ETF"}
CACHE_SECONDS = 3600


@dataclass(frozen=True)
class SearchHit:
    symbol: str  # stored form: no suffix, '.' for share classes
    market: Market
    name: str
    exchange: str  # as Yahoo shows it, e.g. "NASDAQ", "Toronto"
    kind: str  # "stock" or "ETF"
    sector: str | None = None
    industry: str | None = None


def parse_quotes(quotes: list[dict[str, Any]]) -> list[SearchHit]:
    out: list[SearchHit] = []
    seen: set[tuple[str, Market]] = set()
    for q in quotes:
        market = EXCHANGES.get(str(q.get("exchange") or ""))
        kind = KINDS.get(str(q.get("quoteType") or ""))
        raw = str(q.get("symbol") or "")
        if market is None or kind is None or not raw:
            continue
        if market == Market.US and "." in raw:
            continue  # a foreign listing mislabelled as US
        try:
            symbol, parsed = parse_symbol(raw)
        except SymbolError:
            continue
        if parsed != market or (symbol, market) in seen:
            continue
        seen.add((symbol, market))
        name = q.get("longname") or q.get("shortname") or symbol
        out.append(
            SearchHit(
                symbol=symbol,
                market=market,
                name=str(name),
                exchange=str(q.get("exchDisp") or q.get("exchange")),
                kind=kind,
                sector=q.get("sector") or None,
                industry=q.get("industry") or None,
            )
        )
    return out


class YahooSearch:
    name = "yahoo_search"

    def __init__(self, min_interval: float = 1.0) -> None:
        self._limiter = RateLimiter(min_interval)
        self._cache: dict[tuple[str, int], tuple[float, list[SearchHit]]] = {}
        self.requests = 0

    async def search(self, text: str, limit: int = 10) -> list[SearchHit]:
        key = (" ".join(text.lower().split()), limit)
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        await self._limiter.wait()
        self.requests += 1
        try:
            quotes: list[dict[str, Any]] = await asyncio.to_thread(
                lambda: (
                    yf.Search(text, max_results=max(limit, 10), news_count=0, lists_count=0).quotes
                )
            )
        except Exception as exc:  # yfinance raises many exception types
            raise ProviderError(f"Yahoo search failed: {str(exc)[:150]}") from exc
        found = parse_quotes(quotes or [])[:limit]
        if len(self._cache) > 500:
            self._cache.clear()
        self._cache[key] = (time.monotonic(), found)
        return found
