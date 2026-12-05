"""Research kit: research runs (dataset + signal scorecard + walk-forward model comparison),
their report and summary downloads, and saving the suggested model as a new version."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.db.models import ModelProfile, ModelVersion, ResearchRun
from stockscreener.research.config import HORIZONS, ResearchSpec
from stockscreener.research.report import dumps
from stockscreener.research.service import count_running, delete_dataset
from stockscreener.scoring import service as scoring
from stockscreener.scoring.config import ModelConfig

router = APIRouter(prefix="/research", tags=["research"])
NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
MAX_ACTIVE = 1
UNIVERSES = {
    "sp500": "S&P 500",
    "tsx60": "S&P/TSX 60",
    "tsxcomp": "S&P/TSX Composite",
    "both": "S&P 500 + S&P/TSX 60",
}


class CreateResearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: int
    version_id: int | None = None
    name: str | None = Field(default=None, max_length=120)
    spec: ResearchSpec = Field(default_factory=ResearchSpec)


def _bad(exc: Exception, code: int = 422) -> HTTPException:
    if isinstance(exc, ValidationError):
        msgs = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        return HTTPException(status_code=code, detail=msgs[:600])
    return HTTPException(status_code=code, detail=str(exc))


def _headline(run: ResearchRun) -> dict[str, Any] | None:
    s: dict[str, Any] = run.summary or {}
    if not s:
        return None
    comp = (s.get("current_model") or {}).get("composite") or {}
    wf = (s.get("walk_forward") or {}).get("models") or {}
    best = max(wf, key=lambda m: (wf[m].get("all") or [None])[0] or -1, default=None)
    return {
        "current_ic": comp.get("ic"),
        "counts": s.get("counts"),
        "best_model": best,
        "best_ic": (wf[best].get("all") or [None])[0] if best else None,
        "ml_clearly_better": (s.get("walk_forward") or {}).get("ml_clearly_better"),
    }


def _run_out(run: ResearchRun, profile: str | None, version: int | None) -> dict[str, Any]:
    return {
        "id": run.id,
        "name": run.name,
        "status": run.status,
        "progress": run.progress,
        "stage": run.stage,
        "error": run.error,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "profile_id": run.profile_id,
        "profile_name": profile,
        "model_version": version,
        "spec": run.spec,
        "has_dataset": bool(run.dataset_path),
        "headline": _headline(run) if run.status == "done" else None,
    }


async def _owned(db: DbSession, user_id: int, run_id: int) -> ResearchRun:
    run = await db.get(ResearchRun, run_id)
    if run is None or run.user_id != user_id:
        raise HTTPException(status_code=404, detail="Research run not found.")
    return run


async def _labels(db: DbSession, run: ResearchRun) -> tuple[str | None, int | None]:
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


@router.get("/options")
async def options(user: CurrentUser) -> dict[str, Any]:
    return {
        "universes": UNIVERSES,
        "horizons": list(HORIZONS),
        "defaults": ResearchSpec().model_dump(mode="json"),
        "disclaimer": NOT_ADVICE,
    }


@router.post("", status_code=201)
async def create_run(db: DbSession, user: CurrentUser, body: dict[str, Any]) -> dict[str, Any]:
    try:
        req = CreateResearch.model_validate(body)
    except ValidationError as exc:
        raise _bad(exc) from exc
    try:
        pw = await scoring.get_profile(db, user.id, req.profile_id)
        version = (
            await scoring.get_version(db, user.id, req.version_id) if req.version_id else pw.version
        )
    except scoring.ProfileError as exc:
        raise _bad(exc, 404) from exc
    if version.profile_id != pw.profile.id:
        raise _bad(ValueError("That version belongs to another model."))
    if await count_running(db, user.id) >= MAX_ACTIVE:
        raise _bad(ValueError("A research run is already waiting or running."), 429)
    spec = req.spec
    default = f"{pw.profile.name} v{version.version} · {UNIVERSES[spec.universe]}"
    run = ResearchRun(
        user_id=user.id,
        profile_id=pw.profile.id,
        model_version_id=version.id,
        name=((req.name or "").strip() or default)[:120],
        spec=spec.model_dump(mode="json"),
        model_config_snapshot=version.config,
        status="queued",
        stage="Waiting to start",
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    if not await enqueue("research_job", run.id):
        run.status, run.error = "failed", "Couldn't start: the job queue isn't reachable."
        run.finished_at = datetime.now(UTC)
        await db.commit()
    return _run_out(run, pw.profile.name, version.version)


@router.get("")
async def list_runs(
    db: DbSession, user: CurrentUser, limit: int = Query(50, le=200)
) -> list[dict[str, Any]]:
    runs = (
        await db.scalars(
            select(ResearchRun)
            .where(ResearchRun.user_id == user.id)
            .order_by(ResearchRun.id.desc())
            .limit(limit)
        )
    ).all()
    out = []
    for r in runs:
        name, version = await _labels(db, r)
        out.append(_run_out(r, name, version))
    return out


@router.get("/{run_id}")
async def get_run(db: DbSession, user: CurrentUser, run_id: int) -> dict[str, Any]:
    run = await _owned(db, user.id, run_id)
    name, version = await _labels(db, run)
    return {
        **_run_out(run, name, version),
        "model_config": run.model_config_snapshot,
        "summary": run.summary,
        "report": run.report,
        "suggested_config": run.suggested_config,
        "disclaimer": NOT_ADVICE,
    }


def _download(content: str, media: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _done(run: ResearchRun) -> None:
    if run.status != "done":
        raise _bad(ValueError("This run hasn't finished."), 409)


@router.get("/{run_id}/report.md")
async def report_file(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    _done(run)
    return _download(run.report or "", "text/markdown", f"research_{run_id}_report.md")


@router.get("/{run_id}/summary.json")
async def summary_file(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    _done(run)
    return _download(
        dumps(run.summary or {}), "application/json", f"research_{run_id}_summary.json"
    )


class SaveSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


@router.post("/{run_id}/save-suggestion", status_code=201)
async def save_suggestion(
    db: DbSession, user: CurrentUser, run_id: int, body: SaveSuggestion
) -> dict[str, Any]:
    """Saves the suggested weights as a new version of the run's model (never overwrites)."""
    run = await _owned(db, user.id, run_id)
    _done(run)
    if not run.suggested_config or run.profile_id is None:
        raise _bad(ValueError("No suggestion to save (or the model was deleted)."), 409)
    try:
        config = ModelConfig.model_validate(run.suggested_config)
        pw = await scoring.get_profile(db, user.id, run.profile_id)
    except (ValidationError, scoring.ProfileError) as exc:
        raise _bad(exc) from exc
    _, based_on = await _labels(db, run)
    stale = pw.version.id != run.model_version_id
    note = body.note or f"Suggested by research run {run.id} (based on v{based_on})"
    v = await scoring.save_version(db, user.id, run.profile_id, config, note)
    return {
        "profile_id": run.profile_id,
        "version": v.version,
        "version_id": v.id,
        "warning": (
            f"The model had newer versions than v{based_on}; this replaces their weights."
            if stale
            else None
        ),
    }


@router.delete("/{run_id}", status_code=204)
async def delete_run(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    if run.status == "running":
        raise _bad(ValueError("Wait for it to finish (or fail) before deleting it."), 409)
    delete_dataset(run)
    await db.delete(run)
    await db.commit()
    return Response(status_code=204)
