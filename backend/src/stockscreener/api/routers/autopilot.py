"""Autopilot (ADR 0016): settings, the champion and why it is trusted, challengers, the
decision log. Never places a real order (rule 8)."""

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Response

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.autopilot import service
from stockscreener.autopilot.export import build_export
from stockscreener.autopilot.service import AutopilotError, SettingsIn
from stockscreener.scoring.service import ProfileError

router = APIRouter(prefix="/autopilot", tags=["autopilot"])
NOT_ADVICE = "Personal research tool, not investment advice."


@router.get("")
async def overview(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    out = await service.overview(db, user.id)
    out["disclaimer"] = NOT_ADVICE
    return out


@router.put("/settings")
async def update_settings(db: DbSession, user: CurrentUser, body: SettingsIn) -> dict[str, Any]:
    try:
        st = await service.update_settings(db, user.id, body)
    except (AutopilotError, ProfileError) as exc:
        code = 404 if "not found" in str(exc) else 422
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return service.settings_out(st)


@router.post("/run")
async def run_now(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """One Autopilot step now (it also runs every half hour)."""
    st = await service.get_settings(db, user.id)
    if not st.enabled:
        raise HTTPException(status_code=422, detail="Switch Autopilot on first.")
    return await service.tick(db, user.id, datetime.now(UTC), enqueue)


@router.get("/progress")
async def progress(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """Whether Autopilot is working toward the goal: a verdict and each check's finding."""
    st = await service.get_settings(db, user.id)
    out = await service.progress_report(db, st, datetime.now(UTC))
    out["disclaimer"] = NOT_ADVICE
    return out


@router.get("/export")
async def export(db: DbSession, user: CurrentUser) -> Response:
    """Everything needed to review how Autopilot is doing, as one JSON file."""
    now = datetime.now(UTC)
    data = await build_export(db, user.id, now)
    name = f"autopilot_export_{now:%Y-%m-%d}.json"
    return Response(
        json.dumps(data, indent=1, default=str),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
