"""Index membership lists from Wikipedia (via the MediaWiki API, CC BY-SA).

- S&P 500: current constituents with "Date added" (removed members aren't listed, so
  history before today is incomplete; see docs/decisions/0002).
- S&P/TSX 60 and S&P/TSX Composite (about 220 Canadian stocks): current constituents.
"""

import io
import logging
from datetime import date
from typing import Any

import httpx
import pandas as pd

from stockscreener.markets import Market
from stockscreener.providers.base import (
    USER_AGENT,
    ProviderError,
    RateLimiter,
    UniverseEntry,
    with_retries,
)

log = logging.getLogger(__name__)

API_URL = "https://en.wikipedia.org/w/api.php"
PAGES = {
    "sp500": "List of S&P 500 companies",
    "tsx60": "S&P/TSX 60",
    "tsxcomp": "S&P/TSX Composite Index",
}


def _clean(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _find_table(tables: list[pd.DataFrame], must_have: set[str]) -> pd.DataFrame:
    for t in tables:
        cols = {str(c).strip().lower() for c in t.columns}
        if must_have <= cols:
            t.columns = [str(c).strip().lower() for c in t.columns]
            return t
    raise ProviderError(f"No table with columns {sorted(must_have)} found on the page.")


def parse_sp500(html: str) -> list[UniverseEntry]:
    table = _find_table(pd.read_html(io.StringIO(html)), {"symbol", "security", "gics sector"})
    entries = []
    for row in table.to_dict("records"):
        symbol = _clean(row.get("symbol"))
        if not symbol:
            continue
        added = _clean(row.get("date added"))
        cik = _clean(row.get("cik"))
        entries.append(
            UniverseEntry(
                symbol=symbol.replace("-", ".").upper(),
                market=Market.US,
                name=_clean(row.get("security")) or symbol,
                sector=_clean(row.get("gics sector")),
                industry=_clean(row.get("gics sub-industry")),
                cik=str(int(float(cik))).zfill(10) if cik else None,
                added_on=_parse_date(added),
            )
        )
    return entries


def parse_tsx(html: str) -> list[UniverseEntry]:
    """A TSX constituents table (the TSX 60 and Composite pages share its layout)."""
    tables = pd.read_html(io.StringIO(html))
    table = None
    for must in ({"symbol", "company"}, {"ticker", "company"}, {"symbol", "name"}):
        try:
            table = _find_table(tables, must)
            break
        except ProviderError:
            continue
    if table is None:
        raise ProviderError("TSX constituents table not found.")
    sym_col = "symbol" if "symbol" in table.columns else "ticker"
    name_col = "company" if "company" in table.columns else "name"
    sector_col = next((c for c in table.columns if "sector" in c), None)
    industry_col = next((c for c in table.columns if "industry" in c), None)
    entries = []
    for row in table.to_dict("records"):
        symbol = _clean(row.get(sym_col))
        if not symbol:
            continue
        symbol = symbol.upper().removeprefix("TSX:").strip()
        symbol = symbol.removesuffix(".TO").replace("-", ".").replace(" ", "")
        entries.append(
            UniverseEntry(
                symbol=symbol,
                market=Market.TSX,
                name=_clean(row.get(name_col)) or symbol,
                sector=_clean(row.get(sector_col)) if sector_col else None,
                industry=_clean(row.get(industry_col)) if industry_col else None,
                cik=None,
                added_on=None,
            )
        )
    return entries


parse_tsx60 = parse_tsx


def _parse_date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return pd.to_datetime(text[:10]).date()
    except (ValueError, TypeError):
        return None


class WikipediaUniverse:
    name = "wikipedia"

    def __init__(self) -> None:
        self._limiter = RateLimiter(3.0)

    async def _page_html(self, title: str) -> str:
        async def call() -> str:
            await self._limiter.wait()
            async with httpx.AsyncClient(timeout=60, headers={"User-Agent": USER_AGENT}) as c:
                r = await c.get(
                    API_URL,
                    params={
                        "action": "parse",
                        "page": title,
                        "prop": "text",
                        "format": "json",
                        "formatversion": "2",
                        "redirects": "1",
                    },
                )
                r.raise_for_status()
                data = r.json()
            if "parse" not in data:
                raise ProviderError(f"Wikipedia: {data.get('error', data)}")
            return str(data["parse"]["text"])

        return await with_retries(call, attempts=5, base_delay=10, what=f"Wikipedia '{title}'")

    async def members(self, list_slug: str) -> list[UniverseEntry]:
        if list_slug not in PAGES:
            raise ProviderError(f"Unknown list {list_slug}")
        html = await self._page_html(PAGES[list_slug])
        return parse_sp500(html) if list_slug == "sp500" else parse_tsx(html)
