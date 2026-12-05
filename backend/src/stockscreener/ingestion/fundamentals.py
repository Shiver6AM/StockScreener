"""Fundamentals ingestion: SEC filings/facts/Form 4/earnings releases and Yahoo fallbacks."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import (
    EarningsEvent,
    FundamentalFact,
    InsiderTransaction,
    SecFiling,
    Security,
)
from stockscreener.db.session import rollback_and_reload
from stockscreener.fundamentals.concepts import FINANCIAL_REPORT_FORMS
from stockscreener.fundamentals.facts import Fact, extract_facts
from stockscreener.fundamentals.form4 import parse_form4
from stockscreener.fundamentals.mapping import match_cik
from stockscreener.markets import Market, display_symbol
from stockscreener.providers.base import ProviderError
from stockscreener.providers.sec import SecClient, fallback_available_at, pad_cik, parse_filings
from stockscreener.providers.yahoo_fundamentals import YahooFundamentals

log = logging.getLogger(__name__)
EASTERN = ZoneInfo("America/New_York")
FORM4_FORMS = {"4", "4/A"}


@dataclass
class FundReport:
    companies: int = 0
    facts_updated: list[str] = field(default_factory=list)
    form4_filings: int = 0
    insider_rows: int = 0
    earnings_releases: int = 0
    changed_ids: set[int] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


async def sync_cik_map(
    db: AsyncSession, client: SecClient, securities: list[Security]
) -> dict[str, int]:
    """Assign SEC CIKs and the fundamentals source to securities."""
    companies = await client.companies()
    by_ticker = {c.ticker: c for c in companies}
    by_cik = {c.cik: c for c in companies}
    matched = unmatched = 0
    for sec in securities:
        company = None
        if sec.cik and pad_cik(sec.cik) in by_cik and sec.market == Market.US.value:
            company = by_cik[pad_cik(sec.cik)]
        if company is None:
            company = match_cik(sec.symbol, Market(sec.market), sec.name, companies, by_ticker)
        if company is not None:
            sec.cik = company.cik
            sec.fundamentals_source = "sec"
            matched += 1
        else:
            if sec.fundamentals_source == "sec":
                sec.cik = None
            sec.fundamentals_source = "yahoo"
            unmatched += 1
    await db.commit()
    return {"sec": matched, "yahoo": unmatched}


async def _store_facts(
    db: AsyncSession, sec_id: int, facts: list[Fact], source: str, estimated: bool
) -> int:
    await db.execute(delete(FundamentalFact).where(FundamentalFact.security_id == sec_id))
    if not facts:
        return 0
    rows = [
        {
            "security_id": sec_id,
            "metric": f.metric,
            "period_type": f.period_type,
            "period_end": f.period_end,
            "available_at": f.available_at,
            "period_start": f.period_start,
            "value": f.value,
            "unit": f.unit[:16],
            "form": f.form,
            "accession": f.accession,
            "source": source,
            "date_estimated": estimated,
        }
        for f in facts
    ]
    for i in range(0, len(rows), 2000):
        await db.execute(
            insert(FundamentalFact).values(rows[i : i + 2000]).on_conflict_do_nothing()
        )
    return len(rows)


def _event_date(accepted: datetime | None, filed: date) -> date:
    if accepted is None:
        return filed
    local = accepted.astimezone(EASTERN)
    # After the close, the market reacts on the next day; keep the calendar date (the
    # signal's available_at handles timing).
    return local.date()


async def update_company(
    db: AsyncSession,
    client: SecClient,
    sec: Security,
    report: FundReport,
    now: datetime | None = None,
) -> None:
    """Fetch the filing list; on new financial reports re-extract facts; parse new Form 4s;
    record earnings releases (8-K item 2.02)."""
    if not sec.cik:
        return
    now = now or datetime.now(UTC)
    label = display_symbol(sec.symbol, sec.market)
    payload = await client.submissions(sec.cik)
    if payload is None:
        report.warnings.append(f"{label}: SEC has no filings for CIK {sec.cik}")
        return
    filings = parse_filings(payload)
    known = {
        r.accession: r
        for r in await db.scalars(select(SecFiling).where(SecFiling.security_id == sec.id))
    }
    for f in filings:
        if f.accession not in known:
            row = SecFiling(
                accession=f.accession,
                security_id=sec.id,
                form=f.form,
                filing_date=f.filing_date,
                accepted_at=f.accepted_at,
                report_date=f.report_date,
                items=(f.items or "")[:100] or None,
                primary_document=(f.primary_document or "")[:200] or None,
            )
            db.add(row)
            known[f.accession] = row
    await db.flush()

    # 1) Financial facts when there's a new periodic report (or none stored yet)
    new_reports = [
        r for r in known.values() if r.form in FINANCIAL_REPORT_FORMS and not r.processed
    ]
    has_facts = await db.scalar(
        select(FundamentalFact.metric).where(FundamentalFact.security_id == sec.id).limit(1)
    )
    if new_reports or has_facts is None:
        facts_payload = await client.company_facts(sec.cik)
        if facts_payload:
            accepted = {a: r.accepted_at for a, r in known.items() if r.accepted_at}
            facts = extract_facts(facts_payload, accepted)
            if facts:
                await _store_facts(db, sec.id, facts, "sec", estimated=False)
                report.facts_updated.append(label)
                report.changed_ids.add(sec.id)
        for r in new_reports:
            r.processed = True

    # 2) Insider trades (Form 4) within the history window
    cutoff = (now - timedelta(days=get_settings().insider_history_days)).date()
    if sec.insider_history_from is None or sec.insider_history_from > cutoff:
        # the window grew (or this is the first run): fetch Form 4s skipped as too old
        have = set(
            await db.scalars(
                select(InsiderTransaction.accession)
                .where(InsiderTransaction.security_id == sec.id)
                .distinct()
            )
        )
        for r in known.values():
            if (
                r.form in FORM4_FORMS
                and r.processed
                and r.filing_date >= cutoff
                and r.accession not in have
            ):
                r.processed = False
        sec.insider_history_from = cutoff
    for r in sorted(known.values(), key=lambda r: r.filing_date):
        if r.form not in FORM4_FORMS or r.processed:
            continue
        if r.filing_date < cutoff:
            r.processed = True
            continue
        try:
            xml = await client.form4(sec.cik, _as_filing(r))
        except ProviderError as exc:
            report.warnings.append(f"{label}: Form 4 {r.accession}: {exc}")
            continue
        r.processed = True
        report.form4_filings += 1
        if not xml:
            continue
        try:
            issuer_cik, _symbol, trades = parse_form4(xml)
        except Exception as exc:  # malformed XML
            report.warnings.append(f"{label}: unreadable Form 4 {r.accession} ({exc})")
            continue
        if issuer_cik and pad_cik(issuer_cik) != pad_cik(sec.cik):
            continue  # the company is the *reporting owner* here, not the issuer
        avail = r.accepted_at or fallback_available_at(r.filing_date)
        for t in trades:
            await db.execute(
                insert(InsiderTransaction)
                .values(
                    security_id=sec.id,
                    accession=r.accession,
                    line_no=t.line_no,
                    available_at=avail,
                    insider_name=t.insider_name,
                    insider_cik=t.insider_cik,
                    role=t.role,
                    is_director=t.is_director,
                    is_officer=t.is_officer,
                    is_ten_pct_owner=t.is_ten_pct_owner,
                    transaction_date=t.transaction_date,
                    code=t.code,
                    acquired=t.acquired,
                    shares=t.shares,
                    price=t.price,
                    shares_after=t.shares_after,
                    direct=t.direct,
                    planned_10b5_1=t.planned_10b5_1,
                )
                .on_conflict_do_nothing()
            )
            report.insider_rows += 1
        if trades:
            report.changed_ids.add(sec.id)

    # 3) Earnings releases: 8-K with item 2.02 (Results of Operations)
    for r in known.values():
        if r.processed or r.form not in ("8-K", "8-K/A") or "2.02" not in (r.items or ""):
            if r.form in ("8-K", "8-K/A"):
                r.processed = True
            continue
        event_day = _event_date(r.accepted_at, r.filing_date)
        stmt = (
            insert(EarningsEvent)
            .values(
                security_id=sec.id,
                event_date=event_day,
                status="reported",
                announced_at=r.accepted_at or fallback_available_at(r.filing_date),
                source="sec",
            )
            .on_conflict_do_update(
                index_elements=["security_id", "event_date"],
                set_={
                    "status": "reported",
                    "announced_at": r.accepted_at or fallback_available_at(r.filing_date),
                },
            )
        )
        await db.execute(stmt)
        r.processed = True
        report.earnings_releases += 1
        report.changed_ids.add(sec.id)
    # Remaining forms we don't use
    for r in known.values():
        if not r.processed and r.form not in FINANCIAL_REPORT_FORMS | FORM4_FORMS:
            r.processed = True
    sec.fundamentals_checked_at = now
    await db.commit()


def _as_filing(r: SecFiling):  # type: ignore[no-untyped-def]
    from stockscreener.providers.sec import Filing

    return Filing(
        r.accession,
        r.form,
        r.filing_date,
        r.accepted_at,
        r.report_date,
        r.items,
        r.primary_document,
    )


async def update_sec(
    db: AsyncSession, client: SecClient, securities: list[Security], now: datetime | None = None
) -> FundReport:
    report = FundReport()
    for sec in securities:
        if not sec.cik or sec.fundamentals_source != "sec":
            continue
        report.companies += 1
        label = display_symbol(sec.symbol, sec.market)
        try:
            await update_company(db, client, sec, report, now)
        except ProviderError as exc:
            await rollback_and_reload(db, securities)
            report.warnings.append(f"{label}: {exc}")
    return report


async def update_yahoo(
    db: AsyncSession, yahoo: YahooFundamentals, securities: list[Security], report: FundReport
) -> None:
    """Earnings for every security, and Yahoo statements for those without SEC data. One
    stock failing (Yahoo often refuses requests) doesn't stop the others."""
    for sec in securities:
        label = display_symbol(sec.symbol, sec.market)
        try:
            await update_earnings(db, yahoo, sec, report)
            if sec.fundamentals_source != "sec":
                await update_yahoo_statements(db, yahoo, sec, report)
        except ProviderError as exc:
            await rollback_and_reload(db, securities)
            report.warnings.append(f"{label}: {exc}")


async def update_earnings(
    db: AsyncSession,
    yahoo: YahooFundamentals,
    sec: Security,
    report: FundReport,
    today: date | None = None,
) -> None:
    """Upcoming date/estimates and last quarters' EPS surprises from Yahoo, merged with the
    SEC announcement timestamps where available."""
    today = today or datetime.now(UTC).date()
    info = await yahoo.earnings(sec.symbol, Market(sec.market))
    await db.execute(
        delete(EarningsEvent).where(
            EarningsEvent.security_id == sec.id, EarningsEvent.status == "upcoming"
        )
    )
    if info.upcoming_date and info.upcoming_date >= today:
        await db.execute(
            insert(EarningsEvent)
            .values(
                security_id=sec.id,
                event_date=info.upcoming_date,
                status="upcoming",
                eps_estimate=info.eps_estimate,
                revenue_estimate=info.revenue_estimate,
                source="yahoo",
            )
            .on_conflict_do_nothing()
        )
    reported = list(
        await db.scalars(
            select(EarningsEvent).where(
                EarningsEvent.security_id == sec.id, EarningsEvent.status == "reported"
            )
        )
    )
    for q_end, actual, estimate, surprise in info.history:
        # The announcement for a quarter is the first release within ~100 days after it.
        match = min(
            (e for e in reported if q_end < e.event_date <= q_end + timedelta(days=100)),
            key=lambda e: e.event_date,
            default=None,
        )
        if match is not None:
            match.period_end = q_end
            match.eps_actual, match.eps_estimate, match.surprise_pct = actual, estimate, surprise
            match.updated_at = datetime.now(UTC)
        else:
            # No SEC timestamp (e.g. TSX-only companies): conservative estimated date.
            est = q_end + timedelta(days=45)
            await db.execute(
                insert(EarningsEvent)
                .values(
                    security_id=sec.id,
                    event_date=est,
                    status="reported",
                    period_end=q_end,
                    announced_at=fallback_available_at(est),
                    eps_actual=actual,
                    eps_estimate=estimate,
                    surprise_pct=surprise,
                    source="yahoo_est",
                )
                .on_conflict_do_nothing()
            )
        report.changed_ids.add(sec.id)
    await db.commit()


async def update_yahoo_statements(
    db: AsyncSession, yahoo: YahooFundamentals, sec: Security, report: FundReport
) -> None:
    facts = await yahoo.statements(sec.symbol, Market(sec.market))
    if facts:
        await _store_facts(db, sec.id, facts, "yahoo", estimated=True)
        report.facts_updated.append(display_symbol(sec.symbol, sec.market))
        report.changed_ids.add(sec.id)
    sec.fundamentals_checked_at = datetime.now(UTC)
    await db.commit()
