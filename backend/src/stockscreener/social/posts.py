"""Reddit posts in one shape, from the official Data API (OAuth) or the public RSS feeds.

Only what the signals need is kept: title, the start of the text, author, community, time,
and (from the API) the post's score, comment count and the author's account age and karma.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from defusedxml import ElementTree as SafeET

from stockscreener.news.feeds import ATOM, clean_text, parse_date

BODY_LIMIT = 1500  # characters of post text kept


@dataclass(frozen=True)
class RawPost:
    platform: str  # reddit
    community: str  # subreddit name, without "r/"
    external_id: str  # e.g. t3_abc123
    url: str
    title: str
    body: str | None
    author: str | None  # None when deleted
    created_at: datetime | None
    score: int | None = None  # upvotes minus downvotes (API only)
    num_comments: int | None = None
    pinned: bool = False


@dataclass(frozen=True)
class AuthorInfo:
    created_at: datetime | None
    karma: int | None


_REDDIT_ID = re.compile(r"/comments/([a-z0-9]+)/")
_USER = re.compile(r"^/?u/")


def _author_name(text: str | None) -> str | None:
    if not text:
        return None
    name = _USER.sub("", text.strip())
    return None if not name or name in ("[deleted]", "AutoModerator") else name[:100]


def parse_reddit_rss(xml_text: str | bytes, community: str) -> list[RawPost]:
    """A subreddit's Atom feed (`/r/<sub>/new/.rss`)."""
    data = xml_text.encode() if isinstance(xml_text, str) else xml_text
    root = SafeET.fromstring(data)
    out: list[RawPost] = []
    for e in root.findall(f"{ATOM}entry"):
        link_el = e.find(f"{ATOM}link")
        url = (link_el.get("href") or "").strip() if link_el is not None else ""
        title = clean_text((e.findtext(f"{ATOM}title") or ""), 300)
        ext = (e.findtext(f"{ATOM}id") or "").strip()
        if not ext:
            m = _REDDIT_ID.search(url)
            ext = f"t3_{m.group(1)}" if m else ""
        if not (url.startswith("http") and title and ext):
            continue
        body = clean_text(e.findtext(f"{ATOM}content"), BODY_LIMIT)
        # the feed's content ends with "submitted by /u/x [link] [comments]"
        if body:
            body = re.sub(r"\s*submitted by\s+/u/\S+.*$", "", body).strip() or None
        out.append(
            RawPost(
                platform="reddit",
                community=community,
                external_id=ext,
                url=url,
                title=title,
                body=body,
                author=_author_name(e.findtext(f"{ATOM}author/{ATOM}name")),
                created_at=parse_date(
                    e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")
                ),
            )
        )
    return out


def parse_reddit_listing(payload: dict[str, Any], community: str) -> list[RawPost]:
    """A Data API listing (`/r/<sub>/new`)."""
    out: list[RawPost] = []
    for child in (payload.get("data") or {}).get("children") or []:
        d = child.get("data") or {}
        if child.get("kind") != "t3" or not d.get("id") or not d.get("title"):
            continue
        ts = d.get("created_utc")
        permalink = str(d.get("permalink") or "")
        out.append(
            RawPost(
                platform="reddit",
                community=str(d.get("subreddit") or community),
                external_id=str(d.get("name") or f"t3_{d['id']}"),
                url=f"https://www.reddit.com{permalink}" if permalink else str(d.get("url", "")),
                title=clean_text(str(d["title"]), 300) or "",
                body=clean_text(d.get("selftext"), BODY_LIMIT),
                author=_author_name(d.get("author")),
                created_at=datetime.fromtimestamp(ts, UTC) if isinstance(ts, int | float) else None,
                score=int(d["score"]) if isinstance(d.get("score"), int | float) else None,
                num_comments=int(d["num_comments"])
                if isinstance(d.get("num_comments"), int | float)
                else None,
                pinned=bool(d.get("stickied")),
            )
        )
    return [p for p in out if p.title and p.url.startswith("http")]


def parse_user_about(payload: dict[str, Any]) -> AuthorInfo:
    d = payload.get("data") or {}
    ts = d.get("created_utc")
    karma = d.get("total_karma")
    if karma is None and ("link_karma" in d or "comment_karma" in d):
        karma = int(d.get("link_karma") or 0) + int(d.get("comment_karma") or 0)
    return AuthorInfo(
        created_at=datetime.fromtimestamp(ts, UTC) if isinstance(ts, int | float) else None,
        karma=int(karma) if isinstance(karma, int | float) else None,
    )
