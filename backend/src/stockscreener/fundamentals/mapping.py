"""Match our securities to SEC filers (CIK numbers).

US stocks match by ticker. TSX stocks match their US listing only when the company names
also agree, because many short tickers are different companies across borders
(TSX "L" is Loblaw, NYSE "L" is Loews; TSX "T" is Telus, NYSE "T" is AT&T).
"""

import re

from stockscreener.markets import Market
from stockscreener.providers.sec import SecCompany

_NOISE = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "ltd",
    "limited",
    "plc",
    "the",
    "group",
    "holdings",
    "holding",
    "sa",
    "nv",
    "ag",
    "llc",
    "lp",
    "trust",
    "of",
    "and",
    "class",
    "a",
    "b",
    "shares",
    "common",
    "new",
    "de",
    "fund",
    "units",
}
US_EXCHANGES = {"NYSE", "Nasdaq", "NASDAQ", "NYSE American", "NYSE Arca", "Cboe", "CBOE"}


def name_tokens(name: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", name.lower().replace("&", " and "))
    return {w for w in words if w not in _NOISE}


def name_similarity(a: str, b: str) -> float:
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return 0.0
    if ta <= tb or tb <= ta:
        return 1.0
    return len(ta & tb) / len(ta | tb)


def sec_ticker(symbol: str) -> str:
    return symbol.upper().replace(".", "-")


def match_cik(
    symbol: str,
    market: Market,
    name: str,
    companies: list[SecCompany],
    by_ticker: dict[str, SecCompany] | None = None,
) -> SecCompany | None:
    by_ticker = by_ticker or {c.ticker: c for c in companies}
    if market == Market.US:
        return by_ticker.get(sec_ticker(symbol))

    # TSX: same base ticker on a US exchange with a matching name, else best name match.
    base = symbol.split(".")[0]
    for t in (sec_ticker(symbol), base):
        c = by_ticker.get(t)
        if c and (c.exchange in US_EXCHANGES) and name_similarity(name, c.name) >= 0.5:
            return c
    best, best_score = None, 0.0
    for c in companies:
        if c.exchange not in US_EXCHANGES:
            continue
        score = name_similarity(name, c.name)
        if score > best_score:
            best, best_score = c, score
    return best if best_score >= 0.75 else None
