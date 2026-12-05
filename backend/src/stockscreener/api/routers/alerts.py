"""Alerts (Phase 7): each user's delivery settings, rules, history and daily briefing."""

from datetime import UTC, datetime, time
from typing import Annotated, Any
from zoneinfo import available_timezones

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.alerts import service
from stockscreener.alerts.briefing import SECTIONS
from stockscreener.alerts.channels import ChannelError, mask_webhook, valid_discord_webhook
from stockscreener.alerts.delivery import valid_timezone
from stockscreener.alerts.rules import (
    KINDS,
    RatingChangeParams,
    ScoreCrossParams,
    describe,
    news_event_options,
    parse_params,
    pattern_options,
)
from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.db.models import AlertEvent, AlertRule, ModelProfile, Watchlist
from stockscreener.scoring.config import RATINGS

router = APIRouter(prefix="/alerts", tags=["alerts"])


class SettingsOut(BaseModel):
    enabled: bool
    webhook: str | None  # masked
    has_webhook: bool
    timezone: str
    quiet_start: str | None
    quiet_end: str | None
    max_per_hour: int
    briefing_enabled: bool
    briefing_hour: int
    briefing_profile_id: int | None
    briefing_weekdays_only: bool
    briefing_sections: list[str]  # the sections included
    last_error: str | None


class SettingsIn(BaseModel):
    enabled: bool | None = None
    # None = keep the current webhook, "" = remove it
    webhook_url: str | None = Field(default=None, max_length=500)
    timezone: str | None = Field(default=None, max_length=64)
    quiet_start: time | None = None
    quiet_end: time | None = None
    clear_quiet_hours: bool = False
    max_per_hour: int | None = Field(default=None, ge=1, le=30)
    briefing_enabled: bool | None = None
    briefing_hour: int | None = Field(default=None, ge=0, le=23)
    briefing_profile_id: int | None = None
    clear_briefing_profile: bool = False
    briefing_weekdays_only: bool | None = None
    briefing_sections: list[str] | None = None  # at least one; all = every section


class RuleIn(BaseModel):
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    watchlist_id: int | None = None  # None = all your watchlists
    enabled: bool = True


class RuleOut(BaseModel):
    id: int
    kind: str
    label: str
    summary: str
    params: dict[str, Any]
    watchlist_id: int | None
    watchlist: str
    enabled: bool
    created_at: datetime


def _fmt(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def _settings_out(s: Any) -> SettingsOut:
    return SettingsOut(
        enabled=s.enabled,
        webhook=mask_webhook(s.discord_webhook_url),
        has_webhook=bool(s.discord_webhook_url),
        timezone=s.timezone,
        quiet_start=_fmt(s.quiet_start),
        quiet_end=_fmt(s.quiet_end),
        max_per_hour=s.max_per_hour,
        briefing_enabled=s.briefing_enabled,
        briefing_hour=s.briefing_hour,
        briefing_profile_id=s.briefing_profile_id,
        briefing_weekdays_only=s.briefing_weekdays_only,
        briefing_sections=list(s.briefing_sections)
        if s.briefing_sections is not None
        else list(SECTIONS),
        last_error=s.last_error,
    )


async def _check_profile(db: AsyncSession, user_id: int, profile_id: int | None) -> None:
    if profile_id is None:
        return
    p = await db.get(ModelProfile, profile_id)
    if p is None or p.user_id != user_id:
        raise HTTPException(status_code=404, detail="Model not found.")


async def _check_watchlist(db: AsyncSession, user_id: int, watchlist_id: int | None) -> None:
    if watchlist_id is None:
        return
    wl = await db.get(Watchlist, watchlist_id)
    if wl is None or wl.user_id != user_id:
        raise HTTPException(status_code=404, detail="Watchlist not found.")


@router.get("/settings")
async def get_settings(db: DbSession, user: CurrentUser) -> SettingsOut:
    s = await service.get_settings_row(db, user.id)
    await db.commit()
    return _settings_out(s)


@router.put("/settings")
async def put_settings(db: DbSession, user: CurrentUser, body: SettingsIn) -> SettingsOut:
    s = await service.get_settings_row(db, user.id)
    if body.webhook_url is not None:
        url = body.webhook_url.strip()
        if url and not valid_discord_webhook(url):
            raise HTTPException(
                status_code=422,
                detail="That isn't a Discord webhook link (https://discord.com/api/webhooks/…).",
            )
        s.discord_webhook_url = url or None
        s.last_error = None
    if body.timezone is not None:
        if not valid_timezone(body.timezone):
            raise HTTPException(status_code=422, detail="Unknown time zone.")
        s.timezone = body.timezone
    if body.clear_quiet_hours:
        s.quiet_start = s.quiet_end = None
    elif body.quiet_start is not None or body.quiet_end is not None:
        if body.quiet_start is None or body.quiet_end is None:
            raise HTTPException(status_code=422, detail="Quiet hours need a start and an end.")
        s.quiet_start, s.quiet_end = body.quiet_start, body.quiet_end
    if body.clear_briefing_profile:
        s.briefing_profile_id = None
    elif body.briefing_profile_id is not None:
        await _check_profile(db, user.id, body.briefing_profile_id)
        s.briefing_profile_id = body.briefing_profile_id
    if body.briefing_sections is not None:
        bad = [k for k in body.briefing_sections if k not in SECTIONS]
        if bad or not body.briefing_sections:
            raise HTTPException(status_code=422, detail="Pick at least one known briefing section.")
        chosen = [k for k in SECTIONS if k in body.briefing_sections]
        s.briefing_sections = None if len(chosen) == len(SECTIONS) else chosen
    fields = ("enabled", "max_per_hour", "briefing_enabled", "briefing_hour")
    for field in (*fields, "briefing_weekdays_only"):
        value = getattr(body, field)
        if value is not None:
            setattr(s, field, value)
    s.updated_at = datetime.now(UTC)
    await db.commit()
    return _settings_out(s)


@router.post("/test")
async def test_message(db: DbSession, user: CurrentUser) -> dict[str, bool]:
    try:
        await service.send_test(db, user.id)
    except ChannelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/kinds")
async def kinds() -> dict[str, Any]:
    return {
        "kinds": [
            {
                "kind": k,
                "label": d.label,
                "description": d.description,
                "defaults": d.params().model_dump(),
            }
            for k, d in KINDS.items()
        ],
        "patterns": [{"key": k, "label": v} for k, v in pattern_options()],
        "news_events": [{"key": k, "label": v} for k, v in news_event_options()],
        "ratings": list(RATINGS),
        "briefing_sections": [{"key": k, "label": v} for k, v in SECTIONS.items()],
        "timezones": sorted(available_timezones()),
    }


async def _validated(db: AsyncSession, user_id: int, body: RuleIn) -> dict[str, Any]:
    try:
        params = parse_params(body.kind, body.params)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(params, RatingChangeParams | ScoreCrossParams):
        await _check_profile(db, user_id, params.profile_id)
    await _check_watchlist(db, user_id, body.watchlist_id)
    return params.model_dump(mode="json")


async def _rules_out(db: AsyncSession, user_id: int, rules: list[AlertRule]) -> list[RuleOut]:
    wl_names = {
        w.id: w.name
        for w in (await db.scalars(select(Watchlist).where(Watchlist.user_id == user_id))).all()
    }
    prof_names = {
        p.id: p.name
        for p in (
            await db.scalars(select(ModelProfile).where(ModelProfile.user_id == user_id))
        ).all()
    }
    out = []
    for r in rules:
        try:
            params = parse_params(r.kind, r.params)
        except ValueError:
            summary = "Settings no longer valid; edit or delete this rule"
        else:
            pid = getattr(params, "profile_id", None)
            name = prof_names.get(pid) if pid else None
            if isinstance(params, RatingChangeParams | ScoreCrossParams) and pid is None:
                name = "default model"
            summary = describe(r.kind, params, name)
        out.append(
            RuleOut(
                id=r.id,
                kind=r.kind,
                label=KINDS[r.kind].label if r.kind in KINDS else r.kind,
                summary=summary,
                params=r.params,
                watchlist_id=r.watchlist_id,
                watchlist=wl_names.get(r.watchlist_id, "?") if r.watchlist_id else "All watchlists",
                enabled=r.enabled,
                created_at=r.created_at,
            )
        )
    return out


async def _owned_rule(db: AsyncSession, user_id: int, rule_id: int) -> AlertRule:
    r = await db.get(AlertRule, rule_id)
    if r is None or r.user_id != user_id:
        raise HTTPException(status_code=404, detail="Rule not found.")
    return r


@router.get("/rules")
async def list_rules(db: DbSession, user: CurrentUser) -> list[RuleOut]:
    rules = (
        await db.scalars(
            select(AlertRule).where(AlertRule.user_id == user.id).order_by(AlertRule.id)
        )
    ).all()
    return await _rules_out(db, user.id, list(rules))


@router.post("/rules", status_code=status.HTTP_201_CREATED)
async def create_rule(db: DbSession, user: CurrentUser, body: RuleIn) -> RuleOut:
    params = await _validated(db, user.id, body)
    r = AlertRule(
        user_id=user.id,
        kind=body.kind,
        params=params,
        watchlist_id=body.watchlist_id,
        enabled=body.enabled,
        created_at=datetime.now(UTC),
    )
    db.add(r)
    await db.commit()
    return (await _rules_out(db, user.id, [r]))[0]


@router.put("/rules/{rule_id}")
async def update_rule(db: DbSession, user: CurrentUser, rule_id: int, body: RuleIn) -> RuleOut:
    r = await _owned_rule(db, user.id, rule_id)
    r.params = await _validated(db, user.id, body)
    r.kind = body.kind
    r.watchlist_id = body.watchlist_id
    r.enabled = body.enabled
    await db.commit()
    return (await _rules_out(db, user.id, [r]))[0]


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(db: DbSession, user: CurrentUser, rule_id: int) -> None:
    r = await _owned_rule(db, user.id, rule_id)
    await db.delete(r)
    await db.commit()


@router.get("/history")
async def history(
    db: DbSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    include_briefings: bool = True,
) -> list[dict[str, Any]]:
    stmt = select(AlertEvent).where(AlertEvent.user_id == user.id)
    if not include_briefings:
        stmt = stmt.where(AlertEvent.kind.not_in(["briefing", "autopilot"]))
    rows = (await db.scalars(stmt.order_by(AlertEvent.created_at.desc()).limit(limit))).all()
    return [
        {
            "id": e.id,
            "kind": e.kind,
            "title": e.title,
            "body": e.body,
            "url": e.url,
            "status": e.status,
            "created_at": e.created_at.isoformat(),
            "sent_at": e.sent_at.isoformat() if e.sent_at else None,
            "error": e.error,
        }
        for e in rows
    ]


@router.post("/run")
async def run_now(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """Check your rules now and send anything pending (quiet hours and limits still apply)."""
    now = datetime.now(UTC)
    raised = await service.raise_alerts(db, user.id, now)
    res = await service.deliver(db, user.id, now)
    return {
        "raised": len(raised),
        "sent": res.sent,
        "expired": res.expired,
        "held": res.held,
        "error": res.error,
    }


@router.post("/clear")
async def clear_pending(db: DbSession, user: CurrentUser) -> dict[str, int]:
    """Drop alerts that are waiting (quiet hours, limit) without sending them."""
    return {"cleared": await service.mark_all_read(db, user.id)}


@router.get("/briefing")
async def briefing(
    db: DbSession, user: CurrentUser, profile_id: int | None = None
) -> dict[str, str]:
    """Today's briefing as it would be sent now (a preview; nothing is sent)."""
    await _check_profile(db, user.id, profile_id)
    text = await service.briefing_text(db, user.id, datetime.now(UTC), profile_id)
    await db.commit()
    return {"text": text}
