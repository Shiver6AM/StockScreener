"""Backtest Lab: saved backtest runs (portfolio, event study, time machine), comparison."""

from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import ValidationError
from sqlalchemy import select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.backtest.config import BacktestSpec, default_strategy
from stockscreener.backtest.events import RATING_PREFIX
from stockscreener.backtest.service import count_running
from stockscreener.db.models import BacktestRun, ModelProfile, ModelVersion
from stockscreener.markets import Market, last_completed_session
from stockscreener.scoring import service as scoring
from stockscreener.scoring.catalog import CATEGORIES, signal_catalog
from stockscreener.scoring.config import RATINGS

router = APIRouter(prefix="/backtests", tags=["backtests"])
NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
MAX_ACTIVE = 3
EARLIEST = date(2000, 1, 1)
UNIVERSES = {
    "sp500": "S&P 500",
    "tsx60": "S&P/TSX 60",
    "tsxcomp": "S&P/TSX Composite",
    "all": "Everything tracked",
    "watchlist": "My watchlists",
    "symbols": "Chosen stocks",
}


def _bad(exc: Exception, code: int = 422) -> HTTPException:
    if isinstance(exc, ValidationError):
        msgs = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        return HTTPException(status_code=code, detail=msgs[:600])
    return HTTPException(status_code=code, detail=str(exc))


@router.get("/options")
async def options(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """Choices for the Backtest Lab form: universes, events to study, default rules."""
    profiles = await scoring.list_profiles(db, user.id)
    events = [
        {"type": e.signal_type, "label": e.label, "category": CATEGORIES[e.category]}
        for e in signal_catalog()
        if e.kind == "event"
    ]
    events = [
        {"type": f"{RATING_PREFIX}{r}", "label": f"Rating changed to {r}", "category": "Rating"}
        for r in reversed(RATINGS)
    ] + events
    return {
        "universes": UNIVERSES,
        "events": events,
        "defaults": {
            str(p.profile.id): default_strategy(p.profile.horizon).model_dump() for p in profiles
        },
        "latest_date": max(last_completed_session(m) for m in Market).isoformat(),
        "earliest_date": EARLIEST.isoformat(),
        "disclaimer": NOT_ADVICE,
    }


def _headline(run: BacktestRun) -> dict[str, Any] | None:
    res: dict[str, Any] = run.results or {}
    if run.mode == "portfolio" and isinstance(res.get("summary"), dict):
        s: dict[str, Any] = res["summary"]
        return {
            "cagr": s["strategy"].get("cagr"),
            "benchmark_cagr": s["benchmark"].get("cagr"),
            "sharpe": s["strategy"].get("sharpe"),
            "max_drawdown": s["strategy"].get("max_drawdown"),
            "trades": s["trades"].get("trades"),
            "win_rate": s["trades"].get("win_rate"),
            "final_equity": s.get("final_equity"),
        }
    if run.mode == "time_machine" and isinstance(res.get("rows"), list):
        return {"stocks": len(res["rows"])}
    if run.mode == "event_study" and isinstance(res.get("events"), dict):
        return {"event_types": len(res["events"].get("types", []))}
    return None


def _run_out(run: BacktestRun, profile: str | None, version: int | None) -> dict[str, Any]:
    spec = run.spec
    return {
        "id": run.id,
        "name": run.name,
        "mode": run.mode,
        "status": run.status,
        "progress": run.progress,
        "stage": run.stage,
        "error": run.error,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "profile_id": run.profile_id,
        "profile_name": profile,
        "model_version": version,
        "universe": spec.get("universe"),
        "start": spec.get("start"),
        "end": spec.get("end"),
        "base_currency": spec.get("base_currency"),
        "headline": _headline(run) if run.status == "done" else None,
    }


async def _owned(db: DbSession, user_id: int, run_id: int) -> BacktestRun:
    run = await db.get(BacktestRun, run_id)
    if run is None or run.user_id != user_id:
        raise HTTPException(status_code=404, detail="Backtest not found.")
    return run


async def _labels(db: DbSession, run: BacktestRun) -> tuple[str | None, int | None]:
    name = (
        await db.scalar(select(ModelProfile.name).where(ModelProfile.id == run.profile_id))
        if run.profile_id
        else None
    )
    version = (
        await db.scalar(select(ModelVersion.version).where(ModelVersion.id == run.model_version_id))
        if run.model_version_id
        else None
    )
    return name, version


def _default_name(spec: BacktestSpec, profile: str, version: int) -> str:
    where = UNIVERSES[spec.universe] if spec.universe != "symbols" else ", ".join(spec.symbols[:4])
    if spec.mode == "time_machine":
        return f"Time machine {spec.start.isoformat()} · {profile} v{version} · {where}"[:120]
    if spec.mode == "event_study":
        return f"Event study · {where} · {spec.start.year}-{spec.end.year}"[:120]
    return f"{profile} v{version} · {where} · {spec.start.year}-{spec.end.year}"[:120]


@router.post("", status_code=201)
async def create_run(db: DbSession, user: CurrentUser, body: dict[str, Any]) -> dict[str, Any]:
    try:
        spec = BacktestSpec.model_validate(body)
    except ValidationError as exc:
        raise _bad(exc) from exc
    latest = max(last_completed_session(m) for m in Market)
    if spec.start < EARLIEST or spec.end > latest:
        raise _bad(ValueError(f"Dates must be between {EARLIEST} and {latest}."))
    try:
        pw = await scoring.get_profile(db, user.id, spec.profile_id)
        version = (
            await scoring.get_version(db, user.id, spec.version_id)
            if spec.version_id
            else pw.version
        )
    except scoring.ProfileError as exc:
        raise _bad(exc, 404) from exc
    if version.profile_id != pw.profile.id:
        raise _bad(ValueError("That version belongs to another model."))
    if await count_running(db, user.id) >= MAX_ACTIVE:
        raise _bad(ValueError(f"You already have {MAX_ACTIVE} backtests waiting or running."), 429)
    spec.version_id = version.id
    run = BacktestRun(
        user_id=user.id,
        profile_id=pw.profile.id,
        model_version_id=version.id,
        mode=spec.mode,
        name=(spec.name or "").strip() or _default_name(spec, pw.profile.name, version.version),
        spec=spec.model_dump(mode="json"),
        model_config_snapshot=version.config,
        status="queued",
        stage="Waiting to start",
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    if not await enqueue("backtest_job", run.id):
        run.status, run.error = "failed", "Couldn't start: the job queue isn't reachable."
        run.finished_at = datetime.now(UTC)
        await db.commit()
    return _run_out(run, pw.profile.name, version.version)


@router.get("")
async def list_runs(
    db: DbSession, user: CurrentUser, mode: str | None = None, limit: int = Query(100, le=500)
) -> list[dict[str, Any]]:
    stmt = select(BacktestRun).where(BacktestRun.user_id == user.id)
    if mode:
        stmt = stmt.where(BacktestRun.mode == mode)
    runs = (await db.scalars(stmt.order_by(BacktestRun.id.desc()).limit(limit))).all()
    profile_rows = await db.execute(
        select(ModelProfile.id, ModelProfile.name).where(ModelProfile.user_id == user.id)
    )
    profiles: dict[int, str] = {pid: name for pid, name in profile_rows.all()}
    vids = [r.model_version_id for r in runs if r.model_version_id]
    versions: dict[int, int] = {}
    if vids:
        rows = await db.execute(
            select(ModelVersion.id, ModelVersion.version).where(ModelVersion.id.in_(vids))
        )
        versions = {vid: v for vid, v in rows.all()}
    return [
        _run_out(
            r,
            profiles.get(r.profile_id) if r.profile_id else None,
            versions.get(r.model_version_id) if r.model_version_id else None,
        )
        for r in runs
    ]


@router.get("/compare")
async def compare_runs(
    db: DbSession, user: CurrentUser, ids: list[int] = Query(..., min_length=2, max_length=6)
) -> dict[str, Any]:
    """Side by side: headline numbers, equity curves rebased to 100, and what differs."""
    out = []
    flats = []
    for rid in ids:
        run = await _owned(db, user.id, rid)
        if run.mode != "portfolio" or run.status != "done" or not run.results:
            raise _bad(ValueError(f"'{run.name}' isn't a finished portfolio backtest."))
        name, version = await _labels(db, run)
        res: dict[str, Any] = run.results
        curve: dict[str, Any] = res["curve"]
        first = curve["equity"][0] or 1.0
        bfirst = next((b for b in curve["benchmark"] if b), None)
        out.append(
            {
                **_run_out(run, name, version),
                "summary": res["summary"],
                "walk_forward": {k: v for k, v in res["walk_forward"].items() if k != "years"},
                "curve": {
                    "dates": curve["dates"],
                    "equity": [round(100 * v / first, 2) for v in curve["equity"]],
                    "benchmark": [
                        round(100 * b / bfirst, 2) if b and bfirst else None
                        for b in curve["benchmark"]
                    ],
                    "drawdown": curve["drawdown"],
                },
            }
        )
        flat: dict[str, Any] = {}
        _flatten("strategy", run.spec.get("strategy"), flat)
        for k in ("universe", "start", "end", "base_currency", "symbols", "oos_fraction"):
            flat[k] = run.spec.get(k)
        flat["model"] = f"{name} v{version}"
        _flatten("model_config", run.model_config_snapshot, flat)
        flats.append(flat)
    keys = sorted(set().union(*flats))
    diffs = [
        {"setting": k, "values": [f.get(k) for f in flats]}
        for k in keys
        if len({repr(f.get(k)) for f in flats}) > 1 and not k.endswith("description")
    ]
    return {"runs": out, "differences": diffs, "disclaimer": NOT_ADVICE}


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}", v, out)
    else:
        out[prefix] = value


@router.get("/{run_id}")
async def get_run(db: DbSession, user: CurrentUser, run_id: int) -> dict[str, Any]:
    run = await _owned(db, user.id, run_id)
    name, version = await _labels(db, run)
    return {
        **_run_out(run, name, version),
        "spec": run.spec,
        "model_config": run.model_config_snapshot,
        "results": run.results,
        "disclaimer": NOT_ADVICE,
    }


@router.delete("/{run_id}", status_code=204)
async def delete_run(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    if run.status == "running":
        raise _bad(ValueError("Wait for it to finish (or fail) before deleting it."), 409)
    await db.delete(run)
    await db.commit()
    return Response(status_code=204)
