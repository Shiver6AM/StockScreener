"""Optimizer: runs that search weightings and trading rules on the design years, check the
winner for overfitting, and suggest a model version plus backtest rules."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.db.models import ModelProfile, ModelVersion, OptimizerRun, ResearchRun
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.service import count_running
from stockscreener.research.report import dumps
from stockscreener.scoring import service as scoring
from stockscreener.scoring.config import ModelConfig

router = APIRouter(prefix="/optimizer", tags=["optimizer"])
NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
MAX_ACTIVE = 1
UNIVERSES = {"sp500": "S&P 500", "tsx60": "S&P/TSX 60", "tsxcomp": "S&P/TSX Composite"}
SIZES = {
    "quick": "Quick (about 25 rule settings; roughly 1-3 hours on the S&P 500)",
    "full": "Full (about 120 rule settings; several hours, leave it overnight)",
}
DEEP = (
    "Deep search of the weights: also tries thousands of weightings inside technical and "
    "fundamental (each group, each signal, the technical share, event half-lives). Adds "
    "roughly 10-30 minutes (quick) or 30-90 minutes (full) on the S&P 500."
)
DEEP_INDICATORS = (
    "Also try indicator settings: the deep search also tries other lengths and thresholds "
    "for the technical indicators (RSI length, MACD lengths, the long moving average, the "
    "52-week window, breakout window, gap and volume-spike sizes, ...), one choice of each "
    "at a time and together with the weights. Turns on the deep search. Adds roughly 10-30 "
    "minutes more on the S&P 500."
)
ML = (
    "Machine-learning model: instead of searching weights, train decision trees "
    "(gradient-boosted) on the design years to rank stocks from every signal with history, "
    "then test them like any model (validation years, overfitting checks, rules). The trees "
    "can find combinations a weighted sum can't, but overfit more easily: only the "
    "validation years count. Pick this to retrain a machine-learning model. Turns the deep "
    "search off."
)


class CreateOptimizer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: int
    version_id: int | None = None
    name: str | None = Field(default=None, max_length=120)
    spec: OptimizerSpec = Field(default_factory=OptimizerSpec)


def _bad(exc: Exception, code: int = 422) -> HTTPException:
    if isinstance(exc, ValidationError):
        msgs = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        return HTTPException(status_code=code, detail=msgs[:600])
    return HTTPException(status_code=code, detail=str(exc))


def _headline(run: OptimizerRun) -> dict[str, Any] | None:
    s: dict[str, Any] = run.summary or {}
    if not s:
        return None
    acc = s.get("acceptance") or []
    val = (s.get("checks") or {}).get("validation") or {}
    w = s.get("weights") or {}
    return {
        "weights": (w.get("candidates") or {}).get(w.get("chosen"), {}).get("label"),
        "weights_changed": w.get("chosen") != "current",
        "validation_sharpe": val.get("sharpe"),
        "index_sharpe": val.get("bench_sharpe"),
        "validation_excess": val.get("excess_cagr"),
        "checks_passed": sum(1 for a in acc if a.get("passed") is True),
        "checks_total": len(acc),
        "trials": run.trials,
    }


def _run_out(run: OptimizerRun, profile: str | None, version: int | None) -> dict[str, Any]:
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
        "headline": _headline(run) if run.status == "done" else None,
    }


async def _owned(db: DbSession, user_id: int, run_id: int) -> OptimizerRun:
    run = await db.get(OptimizerRun, run_id)
    if run is None or run.user_id != user_id:
        raise HTTPException(status_code=404, detail="Optimizer run not found.")
    return run


async def _labels(db: DbSession, run: OptimizerRun) -> tuple[str | None, int | None]:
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
async def options(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    research = (
        await db.execute(
            select(ResearchRun.id, ResearchRun.name)
            .where(ResearchRun.user_id == user.id, ResearchRun.status == "done")
            .order_by(ResearchRun.id.desc())
            .limit(20)
        )
    ).all()
    return {
        "universes": UNIVERSES,
        "sizes": SIZES,
        "deep": DEEP,
        "deep_indicators": DEEP_INDICATORS,
        "ml": ML,
        "research_runs": [{"id": i, "name": n} for i, n in research],
        "defaults": OptimizerSpec().model_dump(mode="json"),
        "disclaimer": NOT_ADVICE,
    }


@router.post("", status_code=201)
async def create_run(db: DbSession, user: CurrentUser, body: dict[str, Any]) -> dict[str, Any]:
    try:
        req = CreateOptimizer.model_validate(body)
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
    spec = req.spec
    if spec.research_run_id is not None:
        rr = await db.get(ResearchRun, spec.research_run_id)
        if rr is None or rr.user_id != user.id or rr.status != "done":
            raise _bad(ValueError("That research run wasn't found or hasn't finished."))
    if await count_running(db, user.id) >= MAX_ACTIVE:
        raise _bad(ValueError("An optimizer run is already waiting or running."), 429)
    if not spec.ml and ModelConfig.model_validate(version.config).ml is not None:
        raise _bad(
            ValueError(
                "This is a machine-learning model: its weights aren't used, so there's nothing "
                "to search. Tick \"Machine-learning model\" to retrain it."
            )
        )
    size = f"trial ({spec.max_stocks} stocks)" if spec.max_stocks else spec.size
    if spec.ml:
        size += " · machine learning"
    elif spec.deep:
        size += " · deep + indicators" if spec.deep_indicators else " · deep"
    default = f"{pw.profile.name} v{version.version} · {UNIVERSES[spec.universe]} · {size}"
    run = OptimizerRun(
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
    if not await enqueue("optimizer_job", run.id):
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
            select(OptimizerRun)
            .where(OptimizerRun.user_id == user.id)
            .order_by(OptimizerRun.id.desc())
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
        "strategy": run.strategy,
        "disclaimer": NOT_ADVICE,
    }


def _download(content: str, media: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _done(run: OptimizerRun) -> None:
    if run.status != "done":
        raise _bad(ValueError("This run hasn't finished."), 409)


@router.get("/{run_id}/report.md")
async def report_file(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    _done(run)
    return _download(run.report or "", "text/markdown", f"optimizer_{run_id}_report.md")


@router.get("/{run_id}/summary.json")
async def summary_file(db: DbSession, user: CurrentUser, run_id: int) -> Response:
    run = await _owned(db, user.id, run_id)
    _done(run)
    return _download(
        dumps(run.summary or {}), "application/json", f"optimizer_{run_id}_summary.json"
    )


class SaveSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


@router.post("/{run_id}/save-suggestion", status_code=201)
async def save_suggestion(
    db: DbSession, user: CurrentUser, run_id: int, body: SaveSuggestion
) -> dict[str, Any]:
    """Saves the suggested weights and cutoffs as a new version of the run's model (never
    overwrites)."""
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
    note = body.note or f"Suggested by optimizer run {run.id} (based on v{based_on})"
    v = await scoring.save_version(db, user.id, run.profile_id, config, note)
    return {
        "profile_id": run.profile_id,
        "version": v.version,
        "version_id": v.id,
        "strategy": run.strategy,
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
    await db.delete(run)
    await db.commit()
    return Response(status_code=204)
