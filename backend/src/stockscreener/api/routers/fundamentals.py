"""Fundamentals, insider trades and earnings for a security; upcoming earnings for a user."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.routers.securities import get_security_or_404
from stockscreener.db.models import (
    EarningsEvent,
    FundamentalFact,
    InsiderTransaction,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.fundamentals.metrics import (
    add_derived,
    blank_for_financials,
    is_financial,
    snapshots,
)
from stockscreener.ingestion.fundamental_signals import daily_fundamentals, load_facts
from stockscreener.markets import display_symbol

router = APIRouter(tags=["fundamentals"])

SNAPSHOT_METRICS = [
    ("revenue_ttm", "Revenue (TTM)", "money"),
    ("net_income_ttm", "Net income (TTM)", "money"),
    ("fcf_ttm", "Free cash flow (TTM)", "money"),
    ("revenue_growth", "Revenue growth (YoY)", "pct"),
    ("earnings_growth", "Earnings growth (YoY)", "pct"),
    ("gross_margin", "Gross margin", "pct"),
    ("operating_margin", "Operating margin", "pct"),
    ("net_margin", "Net margin", "pct"),
    ("roe", "Return on equity", "pct"),
    ("gross_profitability", "Gross profit / assets", "pct"),
    ("debt_to_equity", "Debt / equity", "ratio"),
]
VALUATION_METRICS = [
    ("market_cap", "Market cap", "money"),
    ("pe", "P/E", "ratio"),
    ("ps", "Price / sales", "ratio"),
    ("pb", "Price / book", "ratio"),
    ("ev_ebitda", "EV / EBITDA", "ratio"),
    ("fcf_yield", "FCF yield", "pct"),
]
# metric -> signal type whose stored `value` holds it (for sector comparisons)
SECTOR_COMPARABLE = {
    "revenue_growth": "fundamental.revenue_growth",
    "earnings_growth": "fundamental.earnings_growth",
    "net_margin": "fundamental.net_margin",
    "roe": "fundamental.roe",
    "debt_to_equity": "fundamental.debt_to_equity",
    "fcf_yield": "fundamental.fcf_yield",
    "pe": "fundamental.pe_vs_history",
    "ps": "fundamental.ps_vs_history",
}


def _clean(v: Any) -> Any:
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return None
    return v


async def _sector_percentiles(
    db: DbSession, sec: Security, values: dict[str, Any]
) -> dict[str, float]:
    """Where this stock's latest values rank among tracked stocks in the same sector."""
    if not sec.sector:
        return {}
    peers = select(Security.id).where(Security.sector == sec.sector, Security.id != sec.id)
    out: dict[str, float] = {}
    for metric, sig in SECTOR_COMPARABLE.items():
        mine = values.get(metric)
        if mine is None:
            continue
        latest = (
            select(Signal.security_id, func.max(Signal.date).label("d"))
            .where(Signal.signal_type == sig, Signal.security_id.in_(peers))
            .group_by(Signal.security_id)
            .subquery()
        )
        peer_vals = (
            await db.scalars(
                select(Signal.value)
                .join(
                    latest,
                    (Signal.security_id == latest.c.security_id) & (Signal.date == latest.c.d),
                )
                .where(Signal.signal_type == sig, Signal.value.is_not(None))
            )
        ).all()
        if len(peer_vals) >= 3:
            out[metric] = round(
                sum(1 for p in peer_vals if p is not None and p < mine) / len(peer_vals), 3
            )
    return out


@router.get("/securities/{symbol}/fundamentals")
async def fundamentals(db: DbSession, _user: CurrentUser, symbol: str) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    facts = await load_facts(db, sec.id)
    base = {
        "symbol": display_symbol(sec.symbol, sec.market),
        "source": sec.fundamentals_source,
        "checked_at": sec.fundamentals_checked_at.isoformat()
        if sec.fundamentals_checked_at
        else None,
    }
    if not facts:
        return {**base, "status": "none", "note": _source_note(sec.fundamentals_source)}
    estimated = await db.scalar(
        select(FundamentalFact.date_estimated).where(FundamentalFact.security_id == sec.id).limit(1)
    )
    snaps = snapshots(facts)
    latest = (
        blank_for_financials(add_derived(snaps.tail(1)), sec.sector).row(0, named=True)
        if snaps.height
        else {}
    )
    daily = await daily_fundamentals(db, sec)
    last_daily = daily.tail(1).row(0, named=True) if daily.height else {}

    values = {k: _clean(latest.get(k)) for k, _, _ in SNAPSHOT_METRICS}
    values.update({k: _clean(last_daily.get(k)) for k, _, _ in VALUATION_METRICS})
    own_pct: dict[str, Any] = {}
    if daily.height:
        for metric in ("pe", "ps"):
            col = daily.get_column(metric).drop_nulls()
            if col.len() >= 504 and values.get(metric) is not None:
                hist = col.tail(1260)
                own_pct[metric] = round(float((hist < values[metric]).mean()), 3)
    sector_pct = await _sector_percentiles(db, sec, values)

    def rows(spec: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
        return [
            {
                "key": k,
                "label": label,
                "kind": kind,
                "value": values.get(k),
                "own_history_pct": own_pct.get(k),
                "sector_pct": sector_pct.get(k),
            }
            for k, label, kind in spec
        ]

    financial_note = (
        " Free cash flow, debt/equity and EV/EBITDA aren't shown for financial companies "
        "(banks' cash flows and borrowings work differently)."
        if is_financial(sec.sector)
        else ""
    )
    return {
        **base,
        "status": "ok",
        "note": _source_note(sec.fundamentals_source, bool(estimated)) + financial_note,
        "currency": latest.get("currency"),
        "price_currency": sec.currency,
        "latest_period": latest["period_end"].isoformat() if latest.get("period_end") else None,
        "basis": latest.get("basis"),
        "sector": sec.sector,
        "metrics": rows(SNAPSHOT_METRICS),
        "valuation": rows(VALUATION_METRICS),
        "quarterly": _period_table(facts, "Q", 12),
        "annual": _period_table(facts, "FY", 10),
    }


def _source_note(source: str | None, estimated: bool = False) -> str:
    if source == "sec":
        return "From SEC filings, with exact publication times."
    if source == "yahoo":
        return (
            "From Yahoo Finance (this company doesn't file with the SEC): about 5 years "
            "of history; publication dates are estimated"
        )
    return "No fundamentals source yet."


def _period_table(facts: list[Any], ptype: str, n: int) -> list[dict[str, Any]]:
    """Latest known value per period (most recent version) for the main line items."""
    keep = (
        "revenue",
        "gross_profit",
        "operating_income",
        "net_income",
        "eps_diluted",
        "operating_cash_flow",
        "capex",
    )
    latest: dict[tuple[str, date], tuple[datetime, float]] = {}
    for f in facts:
        if f.period_type != ptype or f.metric not in keep:
            continue
        k = (f.metric, f.period_end)
        if k not in latest or f.available_at > latest[k][0]:
            latest[k] = (f.available_at, f.value)
    ends = sorted({e for _, e in latest}, reverse=True)[:n]
    table = []
    for e in ends:
        row: dict[str, Any] = {"period_end": e.isoformat()}
        for m in keep:
            v = latest.get((m, e))
            row[m] = v[1] if v else None
        if row["operating_cash_flow"] is not None:
            row["free_cash_flow"] = row["operating_cash_flow"] - abs(row["capex"] or 0)
        else:
            row["free_cash_flow"] = None
        table.append(row)
    return table


@router.get("/securities/{symbol}/insiders")
async def insiders(
    db: DbSession,
    _user: CurrentUser,
    symbol: str,
    days: Annotated[int, Query(ge=7, le=730)] = 365,
) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    since = datetime.now(UTC).date() - timedelta(days=days)
    rows = (
        await db.scalars(
            select(InsiderTransaction)
            .where(
                InsiderTransaction.security_id == sec.id,
                InsiderTransaction.transaction_date >= since,
            )
            .order_by(InsiderTransaction.transaction_date.desc())
            .limit(500)
        )
    ).all()
    tx = [
        {
            "date": r.transaction_date.isoformat(),
            "insider": r.insider_name,
            "role": r.role,
            "code": r.code,
            "type": _code_label(r.code),
            "acquired": r.acquired,
            "shares": r.shares,
            "price": r.price,
            "value": r.shares * r.price if r.price else None,
            "shares_after": r.shares_after,
            "planned": r.planned_10b5_1,
        }
        for r in rows
    ]
    cutoff90 = datetime.now(UTC).date() - timedelta(days=90)
    recent = [t for t in tx if date.fromisoformat(str(t["date"])) >= cutoff90]
    buys = [t for t in recent if t["code"] == "P"]
    sells = [t for t in recent if t["code"] == "S"]
    return {
        "symbol": display_symbol(sec.symbol, sec.market),
        "available": sec.fundamentals_source == "sec",
        "note": None
        if sec.fundamentals_source == "sec"
        else "Insider trades are only available for companies that file with the SEC "
        "(Canadian insider filings on SEDI aren't freely available).",
        "summary_90d": {
            "buys": len(buys),
            "buy_value": sum(t["value"] or 0 for t in buys),
            "buyers": len({t["insider"] for t in buys}),
            "sells": len(sells),
            "sell_value": sum(t["value"] or 0 for t in sells),
            "planned_sells": sum(1 for t in sells if t["planned"]),
        },
        "transactions": tx,
    }


def _code_label(code: str) -> str:
    return {
        "P": "Open-market buy",
        "S": "Open-market sale",
        "A": "Award/grant",
        "M": "Option exercise",
        "F": "Tax withholding",
        "G": "Gift",
        "D": "Disposition to issuer",
        "C": "Conversion",
        "X": "Option exercise",
        "J": "Other",
    }.get(code, code)


@router.get("/securities/{symbol}/earnings")
async def earnings(db: DbSession, _user: CurrentUser, symbol: str) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    rows = (
        await db.scalars(
            select(EarningsEvent)
            .where(EarningsEvent.security_id == sec.id)
            .order_by(EarningsEvent.event_date.desc())
            .limit(24)
        )
    ).all()
    today = datetime.now(UTC).date()
    upcoming = next(
        (
            r
            for r in sorted(rows, key=lambda r: r.event_date)
            if r.status == "upcoming" and r.event_date >= today
        ),
        None,
    )
    return {
        "symbol": display_symbol(sec.symbol, sec.market),
        "upcoming": None
        if upcoming is None
        else {
            "date": upcoming.event_date.isoformat(),
            "eps_estimate": upcoming.eps_estimate,
            "revenue_estimate": upcoming.revenue_estimate,
        },
        "history": [
            {
                "date": r.event_date.isoformat(),
                "date_estimated": r.source == "yahoo_est",
                "announced_at": r.announced_at.isoformat() if r.announced_at else None,
                "period_end": r.period_end.isoformat() if r.period_end else None,
                "eps_estimate": r.eps_estimate,
                "eps_actual": r.eps_actual,
                "surprise_pct": r.surprise_pct,
            }
            for r in rows
            if r.status == "reported"
        ],
    }


@router.get("/earnings/upcoming")
async def upcoming_earnings(
    db: DbSession, user: CurrentUser, days: Annotated[int, Query(ge=1, le=90)] = 30
) -> list[dict[str, Any]]:
    """Upcoming earnings for stocks on any of the user's watchlists."""
    today = datetime.now(UTC).date()
    mine = (
        select(WatchlistItem.security_id)
        .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
        .where(Watchlist.user_id == user.id)
    )
    rows = (
        await db.execute(
            select(EarningsEvent, Security)
            .join(Security, Security.id == EarningsEvent.security_id)
            .where(
                EarningsEvent.status == "upcoming",
                EarningsEvent.event_date >= today,
                EarningsEvent.event_date <= today + timedelta(days=days),
                EarningsEvent.security_id.in_(mine),
            )
            .order_by(EarningsEvent.event_date)
        )
    ).all()
    return [
        {
            "date": e.event_date.isoformat(),
            "symbol": display_symbol(s.symbol, s.market),
            "name": s.name,
            "eps_estimate": e.eps_estimate,
        }
        for e, s in rows
    ]
