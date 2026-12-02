"""Find which tracked securities a headline/summary is about.

Methods, strongest first:
- provider: the source tagged the item with a ticker (e.g. Yahoo per-stock news)
- exchange: "(NASDAQ: AAPL)", "(TSX: RY)", "NYSE:BRK.B"
- cashtag: "$AAPL" (only for tickers we track, and not plain dollar amounts)
- name: a distinctive company name ("Royal Bank of Canada", "Nvidia")
Title mentions count more than summary mentions.
"""

import re
from dataclasses import dataclass

from stockscreener.markets import Market

_SUFFIXES = re.compile(
    r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings?|group|"
    r"trust|s\.?a\.?|n\.?v\.?|ag|class [a-c]|the)\.?$",
    re.IGNORECASE,
)
# Single-word company names that are also everyday words; never matched by name alone.
AMBIGUOUS_NAMES = {
    "apple",
    "target",
    "visa",
    "oracle",
    "gap",
    "ford",
    "amazon",
    "shell",
    "block",
    "match",
    "booking",
    "progressive",
    "southern",
    "general",
    "american",
    "international",
    "first",
    "united",
    "national",
    "public",
    "global",
    "best",
    "chemours",
    "insulet",
    "masco",
    "ball",
    "tapestry",
    "fortive",
    "corning",
    "fox",
    "news",
    "lululemon",
    "williams",
    "parker",
    "carrier",
    "brown",
    "edison",
    "cboe",
    "loews",
    "telus",
    "suncor",
    "fortis",
    "emera",
}
_EXCHANGE = re.compile(
    r"\(?\b(NYSE|NASDAQ|Nasdaq|NYSE American|AMEX|TSX|TSXV|NEO|CBOE)\s*:\s*"
    r"([A-Z]{1,5}(?:[.\-][A-Z]{1,2})?)\b"
)
_CASHTAG = re.compile(r"(?<![\w$])\$([A-Z]{1,5}(?:\.[A-Z]{1,2})?)\b")


@dataclass(frozen=True)
class Candidate:
    security_id: int
    symbol: str
    market: Market
    name: str


@dataclass(frozen=True)
class Link:
    security_id: int
    relevance: float
    method: str


def core_name(name: str) -> str:
    n = name.strip()
    for _ in range(3):
        n2 = _SUFFIXES.sub("", n).strip()
        if n2 == n:
            break
        n = n2
    return n


class Linker:
    def __init__(self, candidates: list[Candidate]) -> None:
        self.by_symbol: dict[tuple[str, Market], Candidate] = {}
        self.us_by_symbol: dict[str, Candidate] = {}
        self.tsx_by_symbol: dict[str, Candidate] = {}
        self.names: list[tuple[re.Pattern[str], Candidate]] = []
        for c in candidates:
            self.by_symbol[(c.symbol, c.market)] = c
            (self.us_by_symbol if c.market == Market.US else self.tsx_by_symbol)[c.symbol] = c
            core = core_name(c.name)
            words = core.split()
            if not core or (len(words) == 1 and (len(core) < 5 or core.lower() in AMBIGUOUS_NAMES)):
                continue
            # case-sensitive, whole words; allow possessive ("Nvidia's")
            self.names.append((re.compile(rf"\b{re.escape(core)}(?:'s|\u2019s)?\b"), c))

    def _by_exchange(self, exch: str, sym: str) -> Candidate | None:
        sym = sym.replace("-", ".")
        if exch.upper() in ("TSX", "TSXV", "NEO"):
            return self.tsx_by_symbol.get(sym)
        return self.us_by_symbol.get(sym)

    def link(
        self, title: str, summary: str | None, provider_tickers: tuple[str, ...] = ()
    ) -> list[Link]:
        found: dict[int, Link] = {}

        def add(c: Candidate | None, relevance: float, method: str) -> None:
            if c is None:
                return
            cur = found.get(c.security_id)
            if cur is None or relevance > cur.relevance:
                found[c.security_id] = Link(c.security_id, relevance, method)

        for t in provider_tickers:
            t = t.upper()
            if t.endswith(".TO"):
                add(self.tsx_by_symbol.get(t[:-3].replace("-", ".")), 0.8, "provider")
            else:
                add(self.us_by_symbol.get(t.replace("-", ".")), 0.8, "provider")
        for text, weight in ((title, 1.0), (summary or "", 0.6)):
            for exch, sym in _EXCHANGE.findall(text):
                add(self._by_exchange(exch, sym), weight, "exchange")
            for sym in _CASHTAG.findall(text):
                add(
                    self.us_by_symbol.get(sym) or self.tsx_by_symbol.get(sym),
                    0.9 * weight,
                    "cashtag",
                )
            for pattern, c in self.names:
                if pattern.search(text):
                    add(c, 0.9 * weight, "name")
        # An item naming many companies (market wraps, lists) is about none of them much.
        n = len(found)
        if n > 3:
            found = {
                k: Link(v.security_id, v.relevance * 3 / n, v.method) for k, v in found.items()
            }
        return list(found.values())
