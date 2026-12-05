"""Past S&P 500 membership (R7, docs/MODEL_OPTIMIZATION.md §4b; ADR 0011).

Two free sources:
- fja05680/sp500 on GitHub (MIT licence): the full member list on every date the index
  changed, from 1996 (`S&P 500 Historical Components & Changes (Updated).csv`). It's updated
  every few months.
- Wikipedia's "Historical components of the S&P 500" (CC BY-SA): a table of changes with
  effective dates and company names. It's kept up to date, so it fills the time since the
  CSV's last date, and its names label former members.
"""

import csv
import io
import logging
from dataclasses import dataclass
from datetime import date

import httpx
import pandas as pd

from stockscreener.providers.base import USER_AGENT, ProviderError, RateLimiter, with_retries
from stockscreener.providers.wikipedia import WikipediaUniverse, _clean, _parse_date

log = logging.getLogger(__name__)

SNAPSHOTS_URL = (
    "https://raw.githubusercontent.com/fja05680/sp500/master/"
    "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv"
)
CHANGES_PAGE = "Historical components of the S&P 500"


@dataclass(frozen=True)
class Change:
    effective: date
    added: str | None  # ticker
    added_name: str | None
    removed: str | None
    removed_name: str | None


def norm_ticker(text: str | None) -> str | None:
    t = _clean(text)
    if not t:
        return None
    t = t.upper().replace("-", ".").replace(" ", "")
    return t or None


def parse_snapshots(text: str) -> list[tuple[date, frozenset[str]]]:
    """Rows of `date,"T1,T2,..."`, sorted by date."""
    out = []
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or header[0].strip().lower() != "date":
        raise ProviderError("S&P 500 history: unexpected CSV header")
    for row in reader:
        if len(row) < 2 or not row[0].strip():
            continue
        d = date.fromisoformat(row[0].strip())
        tickers = frozenset(t for t in (norm_ticker(x) for x in row[1].split(",")) if t)
        out.append((d, tickers))
    out.sort(key=lambda r: r[0])
    return out


def parse_changes(html: str) -> list[Change]:
    tables = pd.read_html(io.StringIO(html))
    table = None
    for t in tables:
        if isinstance(t.columns, pd.MultiIndex):
            flat = [" ".join(str(x) for x in c).strip().lower() for c in t.columns]
            if any("removed" in c for c in flat) and any("added" in c for c in flat):
                table = t
                break
    if table is None:
        raise ProviderError("S&P 500 changes table not found.")
    cols = [" ".join(str(x) for x in c).strip().lower() for c in table.columns]

    def col(*words: str) -> int:
        for i, c in enumerate(cols):
            if all(w in c for w in words):
                return i
        raise ProviderError(f"S&P 500 changes table: no column with {words}")

    i_date = col("date")
    i_at, i_an = col("added", "ticker"), col("added", "security")
    i_rt, i_rn = col("removed", "ticker"), col("removed", "security")
    out = []
    for row in table.itertuples(index=False):
        d = _parse_date(_clean(_long_date(row[i_date])))
        if d is None:
            continue
        added, removed = norm_ticker(row[i_at]), norm_ticker(row[i_rt])
        if not added and not removed:
            continue
        out.append(Change(d, added, _clean(row[i_an]), removed, _clean(row[i_rn])))
    out.sort(key=lambda c: c.effective)
    return out


def _long_date(value: object) -> str | None:
    """'October 30, 2026' -> '2026-10-30' (the shared parser reads the first 10 characters)."""
    text = _clean(value)
    if not text:
        return None
    try:
        return pd.to_datetime(text).date().isoformat()
    except (ValueError, TypeError):
        return None


class IndexHistory:
    name = "index_history"

    def __init__(self) -> None:
        self._limiter = RateLimiter(3.0)
        self._wiki = WikipediaUniverse()

    async def snapshots(self) -> list[tuple[date, frozenset[str]]]:
        async def call() -> str:
            await self._limiter.wait()
            async with httpx.AsyncClient(timeout=120, headers={"User-Agent": USER_AGENT}) as c:
                r = await c.get(SNAPSHOTS_URL)
                r.raise_for_status()
                return r.text

        text = await with_retries(call, attempts=4, base_delay=10, what="S&P 500 history CSV")
        return parse_snapshots(text)

    async def changes(self) -> list[Change]:
        return parse_changes(await self._wiki._page_html(CHANGES_PAGE))
