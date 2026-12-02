"""Compute and store fundamental, insider and earnings signals.

Continuous signals are written for the recent window (signal_history_days), incrementally
like technical signals; a security whose facts, insider trades or earnings changed gets a
full rewrite of its window. Earnings-surprise and insider-cluster events are rewritten in full
(they're sparse).
"""

import json
from datetime import timedelta

import polars as pl
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    EarningsEvent,
    FundamentalFact,
    FxRate,
    InsiderTransaction,
    Security,
    Signal,
)
from stockscreener.fundamentals.facts import Fact
from stockscreener.fundamentals.metrics import blank_for_financials, daily_metrics, snapshots
from stockscreener.fundamentals.signals import (
    FUND_SIGNAL_TYPES,
    cluster_buy_events,
    fundamental_signal_frame,
    insider_daily_ratio,
)
from stockscreener.markets import session_close_utc
from stockscreener.prices import load_bars

EVENT_TYPES = ["event.earnings_surprise", "event.insider_cluster_buy"]
INCREMENTAL_OVERLAP = timedelta(days=10)


async def load_facts(db: AsyncSession, security_id: int) -> list[Fact]:
    rows = await db.scalars(
        select(FundamentalFact).where(FundamentalFact.security_id == security_id)
    )
    return [
        Fact(
            r.metric,
            r.period_type,
            r.period_start,
            r.period_end,
            r.value,
            r.unit,
            r.form,
            r.accession,
            r.available_at,
        )
        for r in rows
    ]


async def load_trades(db: AsyncSession, security_id: int) -> pl.DataFrame:
    rows = (
        await db.execute(
            select(
                InsiderTransaction.transaction_date,
                InsiderTransaction.available_at,
                InsiderTransaction.insider_name,
                InsiderTransaction.code,
                InsiderTransaction.shares,
                InsiderTransaction.price,
                InsiderTransaction.planned_10b5_1,
            ).where(InsiderTransaction.security_id == security_id)
        )
    ).all()
    schema: dict[str, pl.DataType | type[pl.DataType]] = {
        "transaction_date": pl.Date,
        "available_at": pl.Datetime("us", "UTC"),
        "insider_name": pl.String,
        "code": pl.String,
        "shares": pl.Float64,
        "price": pl.Float64,
        "planned_10b5_1": pl.Boolean,
    }
    if not rows:
        return pl.DataFrame(schema=schema)
    return pl.DataFrame([tuple(r) for r in rows], schema=schema, orient="row")


async def load_fx(db: AsyncSession) -> pl.DataFrame:
    rows = (await db.execute(select(FxRate.date, FxRate.rate).where(FxRate.pair == "USDCAD"))).all()
    return pl.DataFrame(
        [tuple(r) for r in rows], schema={"date": pl.Date, "rate": pl.Float64}, orient="row"
    )


async def daily_fundamentals(
    db: AsyncSession, sec: Security, fx: pl.DataFrame | None = None
) -> pl.DataFrame:
    """Daily fundamental/valuation panel for one security (used by signals and the API)."""
    facts = await load_facts(db, sec.id)
    bars = await load_bars(db, sec.id)
    if not facts or bars.is_empty():
        return pl.DataFrame()
    snaps = snapshots(facts)
    close_times = pl.DataFrame(
        {
            "date": bars.get_column("date"),
            "close_utc": [session_close_utc(sec.market, d) for d in bars.get_column("date")],
        },
        schema={"date": pl.Date, "close_utc": pl.Datetime("us", "UTC")},
    )
    fx = fx if fx is not None else await load_fx(db)
    daily = blank_for_financials(
        daily_metrics(bars, snaps, close_times, sec.currency, fx), sec.sector
    )
    if daily.is_empty():
        return daily
    return insider_daily_ratio(await load_trades(db, sec.id), daily)


async def compute_and_store(
    db: AsyncSession, sec: Security, fx: pl.DataFrame, full: bool = False
) -> int:
    daily = await daily_fundamentals(db, sec, fx)
    rows: list[dict[str, object]] = []
    if not daily.is_empty():
        last = daily.get_column("date").max()
        cutoff = last - timedelta(days=get_settings().signal_history_days)  # type: ignore[operator]
        sigs = fundamental_signal_frame(daily).filter(pl.col("date") >= cutoff)
        last_stored = (
            None
            if full
            else await db.scalar(
                select(func.max(Signal.date)).where(
                    Signal.security_id == sec.id, Signal.signal_type.in_(FUND_SIGNAL_TYPES)
                )
            )
        )
        if last_stored is None:
            await db.execute(
                delete(Signal).where(
                    Signal.security_id == sec.id, Signal.signal_type.in_(FUND_SIGNAL_TYPES)
                )
            )
        else:
            since = last_stored - INCREMENTAL_OVERLAP
            sigs = sigs.filter(pl.col("date") >= since)
            await db.execute(
                delete(Signal).where(
                    Signal.security_id == sec.id,
                    Signal.signal_type.in_(FUND_SIGNAL_TYPES),
                    (Signal.date >= since) | (Signal.date < cutoff),
                )
            )
        close = {d: session_close_utc(sec.market, d) for d in sigs.get_column("date").unique()}
        rows += [
            {
                "security_id": sec.id,
                "signal_type": r["signal_type"],
                "date": r["date"],
                "value": r["value"],
                "score": r["score"],
                "available_at": close[r["date"]],
                "details": None,
            }
            for r in sigs.to_dicts()
        ]

    # Events (sparse): rewrite fully
    await db.execute(
        delete(Signal).where(Signal.security_id == sec.id, Signal.signal_type.in_(EVENT_TYPES))
    )
    events = await db.scalars(
        select(EarningsEvent).where(
            EarningsEvent.security_id == sec.id,
            EarningsEvent.status == "reported",
            EarningsEvent.surprise_pct.is_not(None),
        )
    )
    for e in events:
        if e.surprise_pct is None:
            continue
        rows.append(
            {
                "security_id": sec.id,
                "signal_type": "event.earnings_surprise",
                "date": e.event_date,
                "value": e.surprise_pct,
                "score": max(-1.0, min(1.0, e.surprise_pct / 10)),
                "available_at": e.announced_at or session_close_utc(sec.market, e.event_date),
                "details": {
                    "label": "Earnings beat" if e.surprise_pct >= 0 else "Earnings miss",
                    "eps_actual": e.eps_actual,
                    "eps_estimate": e.eps_estimate,
                    "date_estimated": e.source == "yahoo_est",
                },
            }
        )
    for d, avail, n in cluster_buy_events(await load_trades(db, sec.id)):
        rows.append(
            {
                "security_id": sec.id,
                "signal_type": "event.insider_cluster_buy",
                "date": d,
                "value": float(n),
                "score": min(1.0, 0.5 + 0.25 * (n - 2) + 0.25),
                "available_at": avail,
                "details": {"label": f"Insider cluster buy ({n} insiders in 30 days)"},
            }
        )
    for i in range(0, len(rows), 3000):
        await db.execute(insert(Signal).values(rows[i : i + 3000]).on_conflict_do_nothing())
    await db.commit()
    return len(rows)


async def compute_fundamental_signals(
    db: AsyncSession, securities: list[Security], full_ids: set[int] | None = None
) -> int:
    fx = await load_fx(db)
    total = 0
    for sec in securities:
        total += await compute_and_store(db, sec, fx, full=sec.id in (full_ids or set()))
    return total


def _jsonable(v: object) -> object:
    return json.loads(json.dumps(v, default=str))
