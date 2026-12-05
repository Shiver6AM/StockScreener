"""Spam, bot and pump checks for social posts.

Per post (stored as flags and a 0..1 spam score; posts at 0.7 or more are ignored, others
count less the higher their score):
- new_account: the account was under 30 days old when it posted (API only);
- low_karma: under 100 karma (API only);
- promo: pump language ("to the moon", "next 100x", "don't miss out", "load up now");
- shouting: a title mostly in capitals;
- many_tickers: names 5 or more stocks;
- coordinated: near-copy of another account's post in the last 48 hours.

Per stock and day, `pump_risk` (in `social/signals.py`): a burst of mentions well above
normal, mostly from flagged posts or low-credibility accounts, while the tone is bullish.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from stockscreener.news.dedup import is_near_duplicate

NEW_ACCOUNT_DAYS = 30
LOW_KARMA = 100
IGNORE_AT = 0.7  # spam score at which a post no longer counts
FLAGGED_AT = 0.3  # spam score at which a post counts as "flagged" for pump risk
COORDINATED_WINDOW = timedelta(hours=48)

WEIGHTS = {
    "new_account": 0.35,
    "low_karma": 0.2,
    "promo": 0.35,
    "shouting": 0.15,
    "many_tickers": 0.2,
    "coordinated": 0.5,
}
FLAG_LABELS = {
    "new_account": f"Account under {NEW_ACCOUNT_DAYS} days old",
    "low_karma": f"Under {LOW_KARMA} karma",
    "promo": "Pump language",
    "shouting": "Title in capitals",
    "many_tickers": "Names many stocks",
    "coordinated": "Copy of another account's post",
}

_PROMO = re.compile(
    r"to the moon|\bmoon(?:ing)?\b|\d{2,}\s?x\b|\b10[- ]?bagger|next (?:big|gme|tesla|nvda)|"
    r"don'?t miss|load(?:ing)? up|before it (?:explodes|rips|takes off)|guaranteed|"
    r"easy money|squeeze (?:is )?(?:coming|imminent)|short squeeze|lambo|"
    r"🚀|💎|ape(?:s)? (?:together|strong)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PostCheck:
    flags: tuple[str, ...]
    score: float


def _shouting(title: str) -> bool:
    letters = [c for c in title if c.isalpha()]
    return len(letters) >= 15 and sum(c.isupper() for c in letters) / len(letters) > 0.7


def check_post(
    title: str,
    body: str | None,
    posted_at: datetime,
    account_created: datetime | None,
    karma: int | None,
    n_links: int,
    coordinated: bool = False,
) -> PostCheck:
    flags: list[str] = []
    if account_created is not None and posted_at - account_created < timedelta(
        days=NEW_ACCOUNT_DAYS
    ):
        flags.append("new_account")
    if karma is not None and karma < LOW_KARMA:
        flags.append("low_karma")
    if _PROMO.search(f"{title} {body or ''}"):
        flags.append("promo")
    if _shouting(title):
        flags.append("shouting")
    if n_links >= 5:
        flags.append("many_tickers")
    if coordinated:
        flags.append("coordinated")
    return PostCheck(tuple(flags), round(min(1.0, sum(WEIGHTS[f] for f in flags)), 3))


def is_coordinated(
    text_hash: int,
    author: str | None,
    posted_at: datetime,
    recent: list[tuple[int, str | None, datetime]],
) -> bool:
    """Near-copy (SimHash) of a post by a different account within the window."""
    return any(
        a != author
        and abs(posted_at - t) <= COORDINATED_WINDOW
        and is_near_duplicate(h, text_hash, threshold=4)
        for h, a, t in recent
    )
