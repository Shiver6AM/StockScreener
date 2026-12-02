"""Data freshness, job history and provider usage (for the status page)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.db.models import FxRate, JobRun, PriceBar, ProviderUsage, Security
from stockscreener.markets import Market, last_completed_session
from stockscreener.securities import tracked_securities

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/data")
async def data_status(db: DbSession, _user: CurrentUser) -> dict[str, Any]:
    now = datetime.now(UTC)
    markets = []
    for m in Market:
        tracked = await tracked_securities(db, m)
        ids = [s.id for s in tracked]
        expected = last_completed_session(m, now)
        latest = (
            dict(
                (
                    await db.execute(
                        select(PriceBar.security_id, func.max(PriceBar.date))
                        .where(PriceBar.security_id.in_(ids))
                        .group_by(PriceBar.security_id)
                    )
                ).all()
            )
            if ids
            else {}
        )
        markets.append(
            {
                "market": m.value,
                "tracked": len(ids),
                "with_data": len(latest),
                "up_to_date": sum(1 for d in latest.values() if d >= expected),
                "latest_bar": max(latest.values()).isoformat() if latest else None,
                "expected_latest": expected.isoformat(),
            }
        )
    fx_latest = await db.scalar(select(func.max(FxRate.date)))
    total_secs = await db.scalar(select(func.count()).select_from(Security))

    last_runs = []
    names = (await db.scalars(select(JobRun.job_name).distinct())).all()
    for name in sorted(names):
        run = await db.scalar(
            select(JobRun)
            .where(JobRun.job_name == name)
            .order_by(JobRun.started_at.desc())
            .limit(1)
        )
        if run:
            details: dict[str, Any] = dict(run.details or {})
            last_runs.append(
                {
                    "job": name,
                    "status": run.status,
                    "started_at": run.started_at.isoformat(),
                    "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                    "warnings": len(list(details.get("warnings", []))),
                    "details": details,
                }
            )
    usage = (
        await db.scalars(
            select(ProviderUsage)
            .where(ProviderUsage.day >= (now - timedelta(days=7)).date())
            .order_by(ProviderUsage.day.desc(), ProviderUsage.provider)
        )
    ).all()
    return {
        "markets": markets,
        "fx_latest": fx_latest.isoformat() if fx_latest else None,
        "securities_total": total_secs or 0,
        "jobs": last_runs,
        "provider_usage": [
            {
                "provider": u.provider,
                "day": u.day.isoformat(),
                "requests": u.requests,
                "errors": u.errors,
            }
            for u in usage
        ],
    }
