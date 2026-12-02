"""Compute and store news signals for securities with recent news."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import NewsAuthor, NewsItem, NewsItemLink, NewsSource, Security, Signal
from stockscreener.markets import last_completed_session, session_close_utc, sessions
from stockscreener.news.signals import (
    NEWS_EVENT_PREFIX,
    NEWS_SIGNALS,
    NewsObs,
    daily_news_signals,
    news_event_rows,
)


async def load_observations(db: AsyncSession, security_id: int, since: datetime) -> list[NewsObs]:
    rows = (
        await db.execute(
            select(
                NewsItem.available_at,
                NewsItem.sentiment,
                NewsItem.sentiment_confidence,
                NewsItem.event_types,
                NewsItemLink.relevance,
                NewsSource.weight,
                NewsAuthor.weight,
                NewsAuthor.muted,
            )
            .join(NewsItemLink, NewsItemLink.item_id == NewsItem.id)
            .join(NewsSource, NewsSource.id == NewsItem.source_id)
            .outerjoin(NewsAuthor, NewsAuthor.id == NewsItem.author_id)
            .where(
                NewsItemLink.security_id == security_id,
                NewsItem.available_at >= since,
                NewsItem.dup_of.is_(None),
                NewsItem.sentiment.is_not(None),
                NewsSource.enabled.is_(True),
            )
        )
    ).all()
    out = []
    for avail, sent, conf, events, rel, src_w, auth_w, muted in rows:
        if muted or sent is None:
            continue
        out.append(
            NewsObs(
                avail,
                float(sent),
                float(conf or 0.0),
                float(rel) * float(src_w) * float(auth_w if auth_w is not None else 1.0),
                tuple(events or ()),
                float(rel),
            )
        )
    return out


async def compute_news_signals(
    db: AsyncSession, security_ids: set[int], now: datetime | None = None
) -> int:
    now = now or datetime.now(UTC)
    window = get_settings().signal_history_days
    total = 0
    for sec in (await db.scalars(select(Security).where(Security.id.in_(security_ids)))).all():
        end = last_completed_session(sec.market, now)
        start = end - timedelta(days=window)
        obs = await load_observations(
            db, sec.id, datetime.combine(start, datetime.min.time(), UTC) - timedelta(days=35)
        )
        days = sessions(sec.market, start, end)
        closes = [(d, session_close_utc(sec.market, d)) for d in days]
        # only sessions within 14 days after some news (no rows for silent periods)
        news_days = {o.available_at.date() for o in obs}
        active = [
            (d, c) for d, c in closes if any(nd <= d <= nd + timedelta(days=14) for nd in news_days)
        ]
        rows = daily_news_signals(obs, active)
        # map each item's calendar date to the session whose close it first precedes
        session_for: dict[date, date] = {}
        for o in obs:
            for d, c in closes:
                if o.available_at <= c:
                    session_for.setdefault(o.available_at.date(), d)
                    break
        events = news_event_rows(obs, session_for)
        close_by_day = dict(closes)
        await db.execute(
            delete(Signal).where(
                Signal.security_id == sec.id,
                Signal.signal_type.in_(list(NEWS_SIGNALS))
                | Signal.signal_type.startswith(NEWS_EVENT_PREFIX),
            )
        )
        values = [
            {
                "security_id": sec.id,
                "signal_type": r["signal_type"],
                "date": r["date"],
                "value": r["value"],
                "score": r["score"],
                "details": r["details"],
                "available_at": close_by_day[r["date"]],  # type: ignore[index]
            }
            for r in rows
        ] + [
            {
                "security_id": sec.id,
                "signal_type": e["signal_type"],
                "date": e["date"],
                "value": e["value"],
                "score": e["score"],
                "details": e["details"],
                "available_at": e["available_at"],
            }
            for e in events
        ]
        for i in range(0, len(values), 3000):
            await db.execute(insert(Signal).values(values[i : i + 3000]).on_conflict_do_nothing())
        await db.commit()
        total += len(values)
    return total
