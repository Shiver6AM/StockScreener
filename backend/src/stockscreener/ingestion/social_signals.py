"""Compute and store social signals for stocks with recent posts.

Each post counts with the account's and community's credibility weight as known when it was
posted (the latest weekly snapshot before it), so a past day's signal never uses a track
record that was only known later. An admin's override replaces the account's weight.
Stocks smaller than SOCIAL_MIN_MARKET_CAP_USD get no social signals (pump-and-dump risk is
highest there, and chatter is easily manipulated).
"""

from bisect import bisect_right
from datetime import UTC, datetime, timedelta

import polars as pl
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    Security,
    Signal,
    SocialAuthor,
    SocialCredibility,
    SocialPost,
    SocialPostLink,
    SocialSource,
)
from stockscreener.markets import last_completed_session, session_close_utc, sessions
from stockscreener.social.signals import SOCIAL_SIGNALS, SocialObs, daily_social_signals

LOOKBACK_EXTRA_DAYS = 35  # 30 days of "normal" chatter + the 3-day window, for social.buzz


class CredibilityHistory:
    """Weekly snapshots per (kind, id): the weight known at any moment."""

    def __init__(self, rows: list[tuple[str, int, datetime, float]]) -> None:
        self._by: dict[tuple[str, int], tuple[list[datetime], list[float]]] = {}
        for kind, eid, at, w in sorted(rows, key=lambda r: r[2]):
            times, weights = self._by.setdefault((kind, eid), ([], []))
            times.append(at)
            weights.append(w)

    def weight(self, kind: str, eid: int | None, at: datetime) -> float:
        if eid is None or (kind, eid) not in self._by:
            return 1.0
        times, weights = self._by[(kind, eid)]
        i = bisect_right(times, at)
        return weights[i - 1] if i else 1.0


async def load_credibility(
    db: AsyncSession, author_ids: set[int], source_ids: set[int]
) -> CredibilityHistory:
    rows = (
        await db.execute(
            select(
                SocialCredibility.kind,
                SocialCredibility.entity_id,
                SocialCredibility.computed_at,
                SocialCredibility.weight,
            ).where(
                ((SocialCredibility.kind == "author") & SocialCredibility.entity_id.in_(author_ids))
                | (
                    (SocialCredibility.kind == "source")
                    & SocialCredibility.entity_id.in_(source_ids)
                )
            )
        )
    ).all()
    return CredibilityHistory([(k, e, t, w) for k, e, t, w in rows])


async def load_observations(
    db: AsyncSession, security_id: int, since: datetime, until: datetime | None = None
) -> list[SocialObs]:
    stmt = (
        select(
            SocialPost.available_at,
            SocialPost.sentiment,
            SocialPost.sentiment_confidence,
            SocialPost.spam_score,
            SocialPost.author_id,
            SocialPost.source_id,
            SocialPostLink.relevance,
            SocialSource.weight,
            SocialAuthor.weight_override,
            SocialAuthor.muted,
        )
        .join(SocialPostLink, SocialPostLink.post_id == SocialPost.id)
        .join(SocialSource, SocialSource.id == SocialPost.source_id)
        .outerjoin(SocialAuthor, SocialAuthor.id == SocialPost.author_id)
        .where(
            SocialPostLink.security_id == security_id,
            SocialPost.available_at >= since,
            SocialPost.sentiment.is_not(None),
            SocialSource.enabled.is_(True),
        )
    )
    if until is not None:
        stmt = stmt.where(SocialPost.available_at <= until)
    rows = [r for r in (await db.execute(stmt)).all() if not r.muted]
    cred = await load_credibility(
        db, {r.author_id for r in rows if r.author_id}, {r.source_id for r in rows}
    )
    out: list[SocialObs] = []
    for r in rows:
        acct = (
            float(r.weight_override)
            if r.weight_override is not None
            else cred.weight("author", r.author_id, r.available_at)
        )
        community = float(r.weight) * cred.weight("source", r.source_id, r.available_at)
        out.append(
            SocialObs(
                available_at=r.available_at,
                sentiment=float(r.sentiment),
                confidence=float(r.sentiment_confidence or 0.0),
                weight=float(r.relevance) * community * acct,
                spam=float(r.spam_score or 0.0),
                account_weight=acct,
            )
        )
    return out


def market_cap_usd(daily: pl.DataFrame, currency: str) -> float | None:
    """Latest shares x close, in USD (the panel's FX is Bank of Canada's, point-in-time)."""
    if daily.is_empty() or not {"shares", "close"} <= set(daily.columns):
        return None
    rows = daily.filter(pl.col("shares").is_not_null() & pl.col("close").is_not_null())
    if rows.is_empty():
        return None
    last = rows.row(-1, named=True)
    cap = float(last["shares"]) * float(last["close"])
    if currency == "CAD":
        rate = last.get("usdcad")
        return cap / float(rate) if rate else None
    return cap


async def _too_small(db: AsyncSession, sec: Security) -> bool:
    limit = get_settings().social_min_market_cap_usd
    if not limit:
        return False
    from stockscreener.ingestion.fundamental_signals import daily_fundamentals

    cap = market_cap_usd(await daily_fundamentals(db, sec), sec.currency)
    return cap is not None and cap < limit  # unknown size: keep (most tracked are large)


async def compute_social_signals(
    db: AsyncSession, security_ids: set[int], now: datetime | None = None
) -> dict[str, int]:
    now = now or datetime.now(UTC)
    window = get_settings().signal_history_days
    written = skipped_small = 0
    for sec in (await db.scalars(select(Security).where(Security.id.in_(security_ids)))).all():
        await db.execute(
            delete(Signal).where(
                Signal.security_id == sec.id, Signal.signal_type.in_(list(SOCIAL_SIGNALS))
            )
        )
        if await _too_small(db, sec):
            skipped_small += 1
            await db.commit()
            continue
        end = last_completed_session(sec.market, now)
        start = end - timedelta(days=window)
        obs = await load_observations(
            db,
            sec.id,
            datetime.combine(start, datetime.min.time(), UTC) - timedelta(days=LOOKBACK_EXTRA_DAYS),
        )
        closes = [(d, session_close_utc(sec.market, d)) for d in sessions(sec.market, start, end)]
        post_days = {o.available_at.date() for o in obs}
        active = [
            (d, c) for d, c in closes if any(pd <= d <= pd + timedelta(days=7) for pd in post_days)
        ]
        rows = daily_social_signals(obs, active)
        close_by_day = dict(closes)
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
        ]
        for i in range(0, len(values), 3000):
            await db.execute(insert(Signal).values(values[i : i + 3000]).on_conflict_do_nothing())
        await db.commit()
        written += len(values)
    return {"signals_written": written, "skipped_small_caps": skipped_small}
