"""News fetchers: generic RSS/Atom feeds and Yahoo per-ticker news (via yfinance)."""

import asyncio
from typing import Any
from urllib.parse import urlparse

import httpx
import yfinance as yf

from stockscreener.markets import Market, yahoo_symbol
from stockscreener.news.feeds import RawItem, parse_feed, parse_yahoo_news
from stockscreener.providers.base import USER_AGENT, ProviderError, RateLimiter, with_retries


class RssFetcher:
    name = "rss"

    def __init__(self, min_interval: float = 1.0) -> None:
        self._limiters: dict[str, RateLimiter] = {}
        self._min_interval = min_interval
        self.requests = 0

    def _limiter(self, url: str) -> RateLimiter:
        host = urlparse(url).netloc
        if host not in self._limiters:
            self._limiters[host] = RateLimiter(self._min_interval)
        return self._limiters[host]

    async def fetch(self, url: str) -> list[RawItem]:
        async def call() -> bytes:
            await self._limiter(url).wait()
            self.requests += 1
            async with httpx.AsyncClient(
                timeout=30,
                follow_redirects=True,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": (
                        "application/rss+xml, application/atom+xml, application/xml, text/xml"
                    ),
                },
            ) as c:
                r = await c.get(url)
                r.raise_for_status()
                return r.content

        body = await with_retries(
            call, attempts=2, base_delay=3, what=f"feed {urlparse(url).netloc}"
        )
        try:
            return parse_feed(body)
        except Exception as exc:  # not XML / not a feed
            raise ProviderError(f"Not a valid RSS/Atom feed ({exc.__class__.__name__})") from exc


class YahooNewsFetcher:
    name = "yahoo_news"

    def __init__(self, min_interval: float = 2.0) -> None:
        self._limiter = RateLimiter(min_interval)
        self.requests = 0

    async def fetch(self, symbol: str, market: Market) -> list[RawItem]:
        ticker = yahoo_symbol(symbol, market)
        await self._limiter.wait()
        self.requests += 1
        try:
            payload: list[dict[str, Any]] = await asyncio.to_thread(
                lambda: yf.Ticker(ticker).get_news(count=20)
            )
        except Exception as exc:
            raise ProviderError(f"Yahoo news for {ticker}: {str(exc)[:150]}") from exc
        return parse_yahoo_news(payload or [], ticker)
