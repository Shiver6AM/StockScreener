"""Parse RSS 2.0 / Atom feeds and Yahoo per-ticker news into one item shape."""

import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET

ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class RawItem:
    url: str
    title: str
    summary: str | None
    published_at: datetime | None
    author: str | None = None
    tickers: tuple[str, ...] = field(default_factory=tuple)  # provider-tagged symbols


def clean_text(text: str | None, limit: int = 2000) -> str | None:
    if not text:
        return None
    t = html.unescape(_TAGS.sub(" ", text))
    t = _WS.sub(" ", t).strip()
    return t[:limit] or None


_EMAIL_NAME = re.compile(r"^\S+@\S+\s*\((.+)\)\s*$")


def clean_author(text: str | None) -> str | None:
    """RSS <author> is often "email (Name)": keep just the name; drop bare emails."""
    if not text:
        return None
    t = text.strip()
    m = _EMAIL_NAME.match(t)
    if m:
        return m.group(1).strip() or None
    return None if "@" in t else t


def parse_date(text: str | None) -> datetime | None:
    if not text:
        return None
    text = text.strip()
    try:
        d = parsedate_to_datetime(text)  # RFC 822 (RSS)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(text.replace("Z", "+00:00"))  # ISO 8601 (Atom)
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC)


def _text(el: Element, *paths: str) -> str | None:
    for p in paths:
        node = el.find(p)
        if node is not None and (node.text or "").strip():
            return node.text.strip()  # type: ignore[union-attr]
    return None


def parse_feed(xml_text: str | bytes) -> list[RawItem]:
    """RSS 2.0 or Atom. Items without a link or title are skipped."""
    data = xml_text.encode() if isinstance(xml_text, str) else xml_text
    root = SafeET.fromstring(data)
    items: list[RawItem] = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = None
            for ln in e.findall(f"{ATOM}link"):
                if ln.get("rel", "alternate") == "alternate" and ln.get("href"):
                    link = ln.get("href")
                    break
            title = clean_text(_text(e, f"{ATOM}title"), 500)
            if not (link and title):
                continue
            items.append(
                RawItem(
                    url=link.strip(),
                    title=title,
                    summary=clean_text(_text(e, f"{ATOM}summary", f"{ATOM}content")),
                    published_at=parse_date(_text(e, f"{ATOM}published", f"{ATOM}updated")),
                    author=_text(e, f"{ATOM}author/{ATOM}name"),
                )
            )
        return items
    channel = root.find("channel")
    for it in (channel if channel is not None else root).iter("item"):
        link = _text(it, "link", "guid")
        title = clean_text(_text(it, "title"), 500)
        if not (link and title and link.startswith("http")):
            continue
        items.append(
            RawItem(
                url=link,
                title=title,
                summary=clean_text(_text(it, "description")),
                published_at=parse_date(_text(it, "pubDate", f"{DC}date")),
                author=clean_author(_text(it, f"{DC}creator", "author")),
            )
        )
    return items


def parse_yahoo_news(payload: list[dict[str, Any]], symbol: str) -> list[RawItem]:
    """yfinance Ticker.news, in both its newer ({"content": {...}}) and older layouts."""
    out: list[RawItem] = []
    for n in payload or []:
        c = n.get("content") if isinstance(n.get("content"), dict) else None
        if c:
            url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get(
                "url"
            )
            title = clean_text(c.get("title"), 500)
            tickers = tuple(
                t.get("symbol", "")
                for t in ((c.get("finance") or {}).get("stockTickers") or [])
                if t.get("symbol")
            )
            item = RawItem(
                url=url or "",
                title=title or "",
                summary=clean_text(c.get("summary")),
                published_at=parse_date(c.get("pubDate") or c.get("displayTime")),
                author=(c.get("provider") or {}).get("displayName"),
                tickers=tickers or (symbol,),
            )
        else:
            ts = n.get("providerPublishTime")
            item = RawItem(
                url=n.get("link") or "",
                title=clean_text(n.get("title"), 500) or "",
                summary=clean_text(n.get("summary")),
                published_at=datetime.fromtimestamp(ts, UTC)
                if isinstance(ts, int | float)
                else None,
                author=n.get("publisher"),
                tickers=tuple(n.get("relatedTickers") or ()) or (symbol,),
            )
        if item.url.startswith("http") and item.title:
            out.append(item)
    return out
