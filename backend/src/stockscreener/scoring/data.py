"""Load PitData from the database. Rows are filtered on `available_at <= until` here too, and
the PointInTimeView filters again on each `as_of`."""

import json
from collections.abc import Sequence
from datetime import date, datetime, timedelta

import polars as pl
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import (
    EarningsEvent,
    FxRate,
    NewsAuthor,
    NewsItem,
    NewsItemLink,
    NewsSource,
    PriceBar,
    Security,
    Signal,
)
from stockscreener.ingestion.signals import benchmark_bars
from stockscreener.markets import Market, session_close_utc
from stockscreener.prices import load_bars
from stockscreener.scoring.catalog import EVENT_PREFIXES
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.engine import NEWS_LOOKBACK_DAYS
from stockscreener.scoring.pit import (
    BarObs,
    EarningsObs,
    FxObs,
    NewsRecord,
    PitData,
    SecurityRef,
    SignalObs,
    earnings_known_at,
    fx_available_at,
)
from stockscreener.technicals.patterns import EVENTS
from stockscreener.technicals.settings import DEFAULT_SETTINGS, TechnicalSettings
from stockscreener.technicals.signals import CONTINUOUS, signal_frame

_TECH_TYPES = {s.key for s in CONTINUOUS} | {f"event.{k}" for k in EVENTS}


def is_technical(signal_type: str) -> bool:
    """Signals computed from prices by `technicals` (and so by the indicator settings)."""
    return signal_type in _TECH_TYPES or signal_type.startswith("candle.")


def security_ref(sec: Security) -> SecurityRef:
    return SecurityRef(sec.id, sec.symbol, sec.market, sec.currency)


def lookbacks(configs: Sequence[ModelConfig]) -> tuple[timedelta, timedelta]:
    """(continuous freshness, event lookback) wide enough for every config."""
    cont = max(
        [7]
        + [
            max(
                c.freshness.technical_days,
                c.freshness.fundamental_days,
                c.freshness.news_days,
                c.freshness.social_days,
            )
            for c in configs
        ]
    )
    hl = 5.0
    for c in configs:
        for cc in c.categories.values():
            for g in cc.groups.values():
                if g.half_life_days:
                    hl = max(hl, g.half_life_days)
    return timedelta(days=cont + 1), timedelta(days=hl * 4 + 1)


async def load_pit_data(
    db: AsyncSession,
    securities: Sequence[Security],
    start: datetime,
    until: datetime,
    configs: Sequence[ModelConfig],
) -> dict[int, PitData]:
    """Everything needed to score `securities` at any as_of in [start, until]."""
    ids = [s.id for s in securities]
    if not ids:
        return {}
    cont_back, event_back = lookbacks(configs)
    is_event = or_(*[Signal.signal_type.startswith(p) for p in EVENT_PREFIXES])
    sig_rows = (
        await db.execute(
            select(
                Signal.security_id,
                Signal.signal_type,
                Signal.date,
                Signal.score,
                Signal.value,
                Signal.available_at,
                Signal.details,
            ).where(
                Signal.security_id.in_(ids),
                Signal.available_at <= until,
                or_(
                    and_(is_event, Signal.date >= (start - event_back).date()),
                    and_(~is_event, Signal.date >= (start - cont_back).date()),
                ),
                ~Signal.signal_type.startswith("news."),  # recomputed from articles
            )
        )
    ).all()
    signals: dict[int, list[SignalObs]] = {i: [] for i in ids}
    for sid, st, d, sc, val, avail, det in sig_rows:
        signals[sid].append(
            SignalObs(st, d, float(sc), val, avail, det if isinstance(det, dict) else None)
        )

    news = await load_news(db, ids, start - timedelta(days=NEWS_LOOKBACK_DAYS + 1), until)

    market_of = {s.id: s.market for s in securities}
    bar_rows = (
        await db.execute(
            select(PriceBar.security_id, PriceBar.date, PriceBar.close, PriceBar.volume).where(
                PriceBar.security_id.in_(ids),
                PriceBar.date >= (start - timedelta(days=40)).date(),
                PriceBar.date <= until.date(),
            )
        )
    ).all()
    bars: dict[int, list[BarObs]] = {i: [] for i in ids}
    for sid, d, close, vol in bar_rows:
        avail = session_close_utc(market_of[sid], d)
        if avail <= until:
            bars[sid].append(BarObs(d, float(close), float(vol), avail))

    tech_settings = {c.technicals for c in configs} or {DEFAULT_SETTINGS}
    if len(tech_settings) > 1:
        raise ValueError("can't load data for models with different indicator settings at once")
    tech_st = next(iter(tech_settings))
    if not tech_st.is_default():  # R10b: the stored signals use the default settings
        tech = await technical_signals(
            db, securities, start - max(cont_back, event_back), until, tech_st
        )
        for i in ids:
            signals[i] = [o for o in signals[i] if not is_technical(o.signal_type)] + tech[i]

    fx: list[FxObs] = []
    if any(s.currency == "CAD" for s in securities):
        fx = await load_fx_obs(db, (start - timedelta(days=14)).date(), until)
    earnings = await load_earnings(db, ids, (start - timedelta(days=1)).date(), until)

    return {
        s.id: PitData(
            security_ref(s),
            signals=signals[s.id],
            news=news[s.id],
            bars=bars[s.id],
            fx=fx,
            earnings=earnings[s.id],
        )
        for s in securities
    }


async def technical_signals(
    db: AsyncSession,
    securities: Sequence[Security],
    since: datetime,
    until: datetime,
    settings: TechnicalSettings,
) -> dict[int, list[SignalObs]]:
    """Technical signals recomputed from each stock's full price history with a model's own
    indicator settings, as the nightly job computes them with the defaults. Only rows dated
    from `since` and known by `until`."""
    # as the nightly job does (ingestion.signals.compute_and_store)
    bench = {m.value: await benchmark_bars(db, m) for m in Market}
    out: dict[int, list[SignalObs]] = {}
    for s in securities:
        bars = await load_bars(db, s.id, end=until.date())
        out[s.id] = []
        if bars.height < 30:  # as the nightly job
            continue
        frame = signal_frame(bars, bench.get(s.market), settings).filter(
            pl.col("date") >= since.date()
        )
        obs = out[s.id]
        for t, d, sc, val, det in frame.select(
            "signal_type", "date", "score", "value", "details"
        ).iter_rows():
            avail = session_close_utc(s.market, d)
            if avail <= until:
                obs.append(SignalObs(t, d, float(sc), val, avail, json.loads(det) if det else None))
    return out


async def load_news(
    db: AsyncSession, ids: Sequence[int], since: datetime, until: datetime
) -> dict[int, list[NewsRecord]]:
    """Scored, de-duplicated articles linked to `ids`, published in (since, until]."""
    news_rows = (
        await db.execute(
            select(
                NewsItem.id,
                NewsItem.title,
                NewsItem.url,
                NewsItem.source_id,
                NewsSource.name,
                NewsItem.author_id,
                NewsAuthor.name,
                NewsItem.available_at,
                NewsItem.sentiment,
                NewsItem.sentiment_confidence,
                NewsItemLink.relevance,
                NewsSource.weight,
                NewsAuthor.weight,
                NewsAuthor.muted,
                NewsItem.event_types,
                NewsItemLink.security_id,
            )
            .join(NewsItemLink, NewsItemLink.item_id == NewsItem.id)
            .join(NewsSource, NewsSource.id == NewsItem.source_id)
            .outerjoin(NewsAuthor, NewsAuthor.id == NewsItem.author_id)
            .where(
                NewsItemLink.security_id.in_(ids),
                NewsItem.available_at > since,
                NewsItem.available_at <= until,
                NewsItem.dup_of.is_(None),
                NewsItem.sentiment.is_not(None),
                NewsSource.enabled.is_(True),
            )
        )
    ).all()
    news: dict[int, list[NewsRecord]] = {i: [] for i in ids}
    for r in news_rows:
        news[r[15]].append(
            NewsRecord(
                item_id=r[0],
                title=r[1],
                url=r[2],
                source_id=r[3],
                source_name=r[4],
                author_id=r[5],
                author_name=r[6],
                available_at=r[7],
                sentiment=float(r[8] or 0.0),
                confidence=float(r[9] or 0.0),
                relevance=float(r[10]),
                source_weight=float(r[11]),
                author_weight=float(r[12]) if r[12] is not None else 1.0,
                author_muted=bool(r[13]),
                events=tuple(r[14] or ()),
            )
        )

    return news


async def load_fx_obs(db: AsyncSession, since: date, until: datetime) -> list[FxObs]:
    """USD/CAD rates from `since`, each known from 17:00 Toronto on its date."""
    out: list[FxObs] = []
    for d, rate in (
        await db.execute(
            select(FxRate.date, FxRate.rate).where(
                FxRate.pair == "USDCAD", FxRate.date >= since, FxRate.date <= until.date()
            )
        )
    ).all():
        if fx_available_at(d) <= until:
            out.append(FxObs(d, float(rate), fx_available_at(d)))
    return out


async def load_earnings(
    db: AsyncSession, ids: Sequence[int], since: date, until: datetime
) -> dict[int, list[EarningsObs]]:
    """Earnings dates on or after `since`, each with when it could first have been known."""
    earn_rows = (
        await db.execute(
            select(
                EarningsEvent.security_id,
                EarningsEvent.event_date,
                EarningsEvent.status,
                EarningsEvent.updated_at,
            ).where(EarningsEvent.security_id.in_(ids), EarningsEvent.event_date >= since)
        )
    ).all()
    earnings: dict[int, list[EarningsObs]] = {i: [] for i in ids}
    for sid, d, status, updated in earn_rows:
        known = earnings_known_at(d, status, updated)
        if known <= until:
            earnings[sid].append(EarningsObs(d, known))
    return earnings
