"""Which tracked stocks a Reddit post is about.

On top of the news linker (exchange tags like "(TSX: RY)" and distinctive company names):
- cashtags ("$TSLA"): strongest; in Canadian communities a ticker listed on both markets is
  read as the TSX listing;
- bare tickers in capitals ("TSLA"): only 3+ letters and not a common word or acronym
  ("ALL", "IT", "CEO", "YOLO"), so ambiguous tickers like F, ALL and IT need a cashtag or the
  company's name.
A post naming many stocks (lists, daily threads) is about none of them much.
"""

import re

from stockscreener.news.linking import Candidate, Link, Linker

# All-caps words that are also tickers but usually mean something else on Reddit
COMMON_WORDS = frozenset(
    (  # noqa: SIM905 - easier to read and edit as text
        "ALL ARE CAN FOR ONE NOW OUT NEW ANY BIG GOOD BEST REAL LOVE FUN WELL TOP LOW HIGH "
        "OPEN PLAY RUN SEE SAY GO SO ON IT AT AM BE DO OR AN BY HAS WAY KEY CASH GAIN LIFE "
        "CEO CFO CTO COO IPO ETF EPS ATH DD TA FA PE YOLO HODL FOMO FUD IMO IMHO TLDR EDIT "
        "USA USD CAD GDP CPI PPI FED SEC IRS TFSA RRSP RESP FHSA LIRA RRIF GIC HISA ETFS NYSE "
        "TSX AMEX OTC API AI EV ITM OTM ATM DTE IV PUT CALL CALLS PUTS LEAPS MOON WSB OP UK "
        "EU CEOS USSR NATO OPEC FDA FTC DOJ ESG EBIT EBITDA FCF ROE ROI YTD QOQ YOY EST PST "
        "UTC CNBC WSJ BTC ETH NFT LOL WTF OMG FYI PSA AMA AND THE YOU HIM HER HIS NOT BUT WHY "
        "HOW WHO WHAT WHEN WILL JUST LIKE GET GOT SELL BUY HOLD LONG SHORT "
    ).split()
)
_CASHTAG = re.compile(r"(?<![\w$])\$([A-Za-z]{1,5}(?:\.[A-Za-z]{1,2})?)\b")
_BARE = re.compile(r"(?<![\w$])([A-Z]{3,5}(?:\.[A-Z]{1,2})?)(?![\w])")

CANADIAN_COMMUNITIES = {"canadianinvestor", "baystreetbets", "personalfinancecanada"}


class SocialLinker:
    def __init__(self, candidates: list[Candidate]) -> None:
        self.base = Linker(candidates)

    def _lookup(self, sym: str, canadian: bool) -> Candidate | None:
        sym = sym.upper().replace("-", ".")
        us, tsx = self.base.us_by_symbol.get(sym), self.base.tsx_by_symbol.get(sym)
        return (tsx or us) if canadian else (us or tsx)

    def link(self, title: str, body: str | None, community: str = "") -> list[Link]:
        canadian = community.lower() in CANADIAN_COMMUNITIES
        # exchange tags and names from the news linker; cashtags handled here (market choice)
        found = {
            lk.security_id: lk
            for lk in self.base.link(_CASHTAG.sub(" ", title), _CASHTAG.sub(" ", body or ""))
        }

        def add(c: Candidate | None, relevance: float, method: str) -> None:
            if c is None:
                return
            cur = found.get(c.security_id)
            if cur is None or relevance > cur.relevance:
                found[c.security_id] = Link(c.security_id, relevance, method)

        for text, weight in ((title, 1.0), (body or "", 0.6)):
            for sym in _CASHTAG.findall(text):
                add(self._lookup(sym, canadian), 0.9 * weight, "cashtag")
            for sym in _BARE.findall(text):
                if sym in COMMON_WORDS:
                    continue
                add(self._lookup(sym, canadian), 0.6 * weight, "ticker")
        n = len(found)
        if n > 3:
            found = {
                k: Link(v.security_id, v.relevance * 3 / n, v.method) for k, v in found.items()
            }
        return list(found.values())
