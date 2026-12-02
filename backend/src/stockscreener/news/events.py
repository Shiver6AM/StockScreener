"""Tag headlines with event types using keyword rules (transparent and fast).

Each event has a direction (+1 / -1 / 0) used by the news event signals.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class NewsEvent:
    key: str
    label: str
    direction: int
    pattern: re.Pattern[str]


def _p(expr: str) -> re.Pattern[str]:
    return re.compile(expr, re.IGNORECASE)


NEWS_EVENTS: list[NewsEvent] = [
    NewsEvent(
        "earnings_beat",
        "Earnings beat",
        1,
        _p(
            r"\b(beats?|tops?|exceeds?|surpass\w*)\b.{0,40}\b(estimates?|expectations?|forecasts?|consensus)\b"
        ),
    ),
    NewsEvent(
        "earnings_miss",
        "Earnings miss",
        -1,
        _p(
            r"\b(miss(es|ed)?|falls? short of|below)\b.{0,40}\b(estimates?|expectations?|forecasts?|consensus)\b"  # noqa: E501
        ),
    ),
    NewsEvent(
        "guidance_raise",
        "Guidance raised",
        1,
        _p(r"\b(raises?|lifts?|boosts?|ups|hikes?)\b.{0,30}\b(guidance|outlook|forecast)\b"),
    ),
    NewsEvent(
        "guidance_cut",
        "Guidance cut",
        -1,
        _p(
            r"\b(cuts?|lowers?|slashes?|reduces?|trims?|withdraws?)\b.{0,30}\b(guidance|outlook|forecast)\b"
        ),
    ),
    NewsEvent("upgrade", "Analyst upgrade", 1, _p(r"\bupgrade[sd]?\b")),
    NewsEvent("downgrade", "Analyst downgrade", -1, _p(r"\bdowngrade[sd]?\b")),
    NewsEvent(
        "price_target_raise",
        "Price target raised",
        1,
        _p(
            r"\b(raises?|lifts?|boosts?|hikes?)\b.{0,25}\bprice target\b"
            r"|\bprice target\b.{0,15}\b(raised|lifted|boosted|increased|hiked)\b"
        ),
    ),
    NewsEvent(
        "price_target_cut",
        "Price target cut",
        -1,
        _p(
            r"\b(cuts?|lowers?|slashes?|trims?)\b.{0,25}\bprice target\b"
            r"|\bprice target\b.{0,15}\b(cut|lowered|slashed|trimmed|reduced)\b"
        ),
    ),
    NewsEvent(
        "buyback", "Share buyback", 1, _p(r"\b(buybacks?|repurchase program|share repurchase)\b")
    ),
    NewsEvent(
        "dividend_raise",
        "Dividend increase",
        1,
        _p(r"\b(raises?|increases?|hikes?|boosts?)\b.{0,20}\bdividend\b"),
    ),
    NewsEvent(
        "dividend_cut",
        "Dividend cut",
        -1,
        _p(r"\b(cuts?|suspends?|slashes?|eliminates?)\b.{0,20}\bdividend\b"),
    ),
    NewsEvent(
        "acquisition",
        "M&A",
        0,
        _p(
            r"\b(acquires?|acquired|acquisition|to acquire|agrees? to buy|deal to buy|merger|takeover|buyout)\b"  # noqa: E501
        ),
    ),
    NewsEvent(
        "regulatory_approval",
        "Regulatory approval",
        1,
        _p(r"\b(FDA|Health Canada|EMA)\b.{0,30}\b(approv\w+|clears?|clearance)\b"),
    ),
    NewsEvent(
        "regulatory_setback",
        "Regulatory setback",
        -1,
        _p(
            r"\b(FDA|regulators?)\b.{0,30}\b(rejects?|declines?|warning letter|complete response letter)\b"  # noqa: E501
        ),
    ),
    NewsEvent(
        "lawsuit",
        "Lawsuit/investigation",
        -1,
        _p(r"\b(sues?|sued|lawsuit|class action|probe|investigation|subpoena|antitrust|fined?)\b"),
    ),
    NewsEvent(
        "executive_change",
        "Executive change",
        0,
        _p(
            r"\b(CEO|CFO|chief executive|chief financial officer)\b.{0,40}\b(resigns?|steps? down|departs?|appointed|names?|ousted|retires?)\b"  # noqa: E501
        ),
    ),
    NewsEvent(
        "layoffs",
        "Layoffs/restructuring",
        0,
        _p(r"\b(layoffs?|job cuts?|cuts? \d[\d,]* jobs|restructuring)\b"),
    ),
    NewsEvent(
        "offering",
        "Share offering",
        -1,
        _p(r"\b(public offering|stock offering|share offering|secondary offering|equity raise)\b"),
    ),
    NewsEvent(
        "bankruptcy", "Bankruptcy risk", -1, _p(r"\b(bankruptcy|chapter 11|insolven\w+|CCAA)\b")
    ),
    NewsEvent("recall", "Product recall", -1, _p(r"\brecall(s|ed)?\b")),
]
EVENT_BY_KEY = {e.key: e for e in NEWS_EVENTS}


def classify(title: str, summary: str | None = None) -> list[str]:
    """Event keys found in the title (summary only used for M&A/regulatory context)."""
    text = title if not summary else f"{title}. {summary[:300]}"
    found = [e.key for e in NEWS_EVENTS if e.pattern.search(text)]
    # Avoid both sides of a pair from the same item (e.g. "upgrade ... downgrade" roundups)
    for a, b in (
        ("earnings_beat", "earnings_miss"),
        ("upgrade", "downgrade"),
        ("guidance_raise", "guidance_cut"),
        ("price_target_raise", "price_target_cut"),
        ("dividend_raise", "dividend_cut"),
    ):
        if a in found and b in found:
            found = [k for k in found if k not in (a, b)]
    return found
