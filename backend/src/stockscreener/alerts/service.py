"""Alerts and briefings against the database: load recent facts about each user's watched
stocks, raise new alerts (one per fact), deliver pending ones, build daily briefings."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.alerts.briefing import EARNINGS_DAYS, BriefingData, Mover, build_briefing
from stockscreener.alerts.channels import AlertChannel, ChannelError, DiscordWebhookChannel
from stockscreener.alerts.delivery import (
    DeliveryRules,
    PendingAlert,
    compose,
    local_today,
    plan_delivery,
    zone,
)
from stockscreener.alerts.rules import (
    LOOKBACK,
    AlertInputs,
    Candidate,
    EarningsParams,
    EarningsSoon,
    InsiderBuy,
    NewsHit,
    PatternHit,
    PumpHit,
    RatingChangeParams,
    RuleSpec,
    ScoreCrossParams,
    ScorePair,
    ScorePoint,
    evaluate_all,
    parse_params,
)
from stockscreener.db.models import (
    AlertEvent,
    AlertRule,
    AlertSettings,
    EarningsEvent,
    InsiderTransaction,
    ModelProfile,
    ModelVersion,
    NewsItem,
    NewsItemLink,
    Score,
    Security,
    Signal,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import display_symbol
from stockscreener.scoring.service import ProfileError, resolve_profile
from stockscreener.technicals.patterns import EVENTS

log = logging.getLogger(__name__)

ChannelFactory = Callable[[str], AlertChannel]
SCORE_DAYS = 14  # calendar days of stored scores read (enough for 5 sessions back)
PUMP_TYPE = "social.pump_risk"


def default_channel(url: str) -> AlertChannel:
    return DiscordWebhookChannel(url)


# --- loading ----------------------------------------------------------------------------


async def watched(db: AsyncSession, user_id: int, watchlist_id: int | None) -> list[Security]:
    """Stocks on one of the user's watchlists, or on any of them."""
    stmt = (
        select(Security)
        .join(WatchlistItem, WatchlistItem.security_id == Security.id)
        .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
        .where(Watchlist.user_id == user_id)
        .distinct()
    )
    if watchlist_id is not None:
        stmt = stmt.where(Watchlist.id == watchlist_id)
    return list((await db.scalars(stmt)).all())


async def _latest_version_ids(db: AsyncSession, profile_ids: Sequence[int]) -> dict[int, int]:
    if not profile_ids:
        return {}
    rows = await db.execute(
        select(ModelVersion.profile_id, func.max(ModelVersion.id))
        .where(ModelVersion.profile_id.in_(profile_ids))
        .group_by(ModelVersion.profile_id)
    )
    return {p: v for p, v in rows.all()}


async def _score_rows(
    db: AsyncSession, version_id: int, ids: Sequence[int], now: datetime
) -> dict[int, list[ScorePoint]]:
    """Recent stored scores per stock, newest first (only those public at `now`)."""
    rows = await db.execute(
        select(Score.security_id, Score.date, Score.composite, Score.rating, Score.available_at)
        .where(
            Score.model_version_id == version_id,
            Score.security_id.in_(ids),
            Score.date >= (now - timedelta(days=SCORE_DAYS)).date(),
            Score.available_at <= now,
        )
        .order_by(Score.security_id, Score.date.desc())
    )
    out: dict[int, list[ScorePoint]] = {}
    for sid, d, comp, rating, avail in rows.all():
        out.setdefault(sid, []).append(ScorePoint(d, comp, rating, avail))
    return out


async def load_inputs(
    db: AsyncSession,
    securities: Sequence[Security],
    profile_ids: Sequence[int],
    now: datetime,
    today: date,
    earnings_days: int = EARNINGS_DAYS,
) -> tuple[AlertInputs, dict[int, dict[int, list[ScorePoint]]]]:
    """Recent facts about these stocks, all public at `now`. Also returns the raw score
    rows per profile (the briefing needs more than the last two)."""
    inp = AlertInputs()
    raw: dict[int, dict[int, list[ScorePoint]]] = {}
    if not securities:
        return inp, raw
    ids = [s.id for s in securities]
    sym = {s.id: display_symbol(s.symbol, s.market) for s in securities}
    since = now - LOOKBACK

    versions = await _latest_version_ids(db, profile_ids)
    for pid, name in (
        await db.execute(
            select(ModelProfile.id, ModelProfile.name).where(ModelProfile.id.in_(list(profile_ids)))
        )
    ).all():
        inp.profile_names[pid] = name
    for pid, vid in versions.items():
        rows = await _score_rows(db, vid, ids, now)
        raw[pid] = rows
        inp.scores[pid] = [
            ScorePair(sid, sym[sid], pts[0], pts[1] if len(pts) > 1 else None)
            for sid, pts in rows.items()
        ]

    pattern_types = [f"event.{k}" for k in EVENTS]
    for sid, stype, d, avail in (
        await db.execute(
            select(Signal.security_id, Signal.signal_type, Signal.date, Signal.available_at).where(
                Signal.security_id.in_(ids),
                Signal.signal_type.in_(pattern_types),
                Signal.available_at >= since,
                Signal.available_at <= now,
            )
        )
    ).all():
        inp.patterns.append(PatternHit(sid, sym[sid], stype.removeprefix("event."), d, avail))

    for t in (
        await db.scalars(
            select(InsiderTransaction).where(
                InsiderTransaction.security_id.in_(ids),
                InsiderTransaction.code == "P",
                InsiderTransaction.acquired.is_(True),
                InsiderTransaction.available_at >= since,
                InsiderTransaction.available_at <= now,
            )
        )
    ).all():
        inp.insider_buys.append(
            InsiderBuy(
                t.security_id,
                sym[t.security_id],
                t.accession,
                t.insider_name,
                t.role,
                t.shares,
                t.price,
                t.available_at,
            )
        )

    for item, link in (
        await db.execute(
            select(NewsItem, NewsItemLink)
            .join(NewsItemLink, NewsItemLink.item_id == NewsItem.id)
            .where(
                NewsItemLink.security_id.in_(ids),
                NewsItem.dup_of.is_(None),
                NewsItem.event_types.is_not(None),
                NewsItem.available_at >= since,
                NewsItem.available_at <= now,
            )
        )
    ).all():
        if not item.event_types:
            continue
        inp.news.append(
            NewsHit(
                link.security_id,
                sym[link.security_id],
                item.id,
                item.title,
                item.url,
                tuple(item.event_types),
                link.relevance,
                item.available_at,
            )
        )

    pump_rows: dict[int, list[tuple[date, float, datetime]]] = {}
    for sid, d, score, avail in (
        await db.execute(
            select(Signal.security_id, Signal.date, Signal.score, Signal.available_at)
            .where(
                Signal.security_id.in_(ids),
                Signal.signal_type == PUMP_TYPE,
                Signal.available_at >= since - timedelta(days=4),
                Signal.available_at <= now,
            )
            .order_by(Signal.security_id, Signal.date)
        )
    ).all():
        pump_rows.setdefault(sid, []).append((d, -score, avail))
    for sid, pts in pump_rows.items():
        for i, (d, risk, avail) in enumerate(pts):
            if avail < since:
                continue
            prev = pts[i - 1] if i else None
            prev_risk = prev[1] if prev is not None and (d - prev[0]).days <= 4 else 0.0
            inp.pumps.append(PumpHit(sid, sym[sid], d, risk, prev_risk, avail))

    horizon = max(earnings_days, 30)
    for sid, d in (
        await db.execute(
            select(EarningsEvent.security_id, EarningsEvent.event_date).where(
                EarningsEvent.security_id.in_(ids),
                EarningsEvent.status == "upcoming",
                EarningsEvent.event_date >= today,
                EarningsEvent.event_date <= today + timedelta(days=horizon),
            )
        )
    ).all():
        inp.earnings.append(EarningsSoon(sid, sym[sid], d))
    return inp, raw


# --- raising alerts ---------------------------------------------------------------------


async def get_settings_row(db: AsyncSession, user_id: int) -> AlertSettings:
    """The user's settings, created with defaults the first time."""
    row = await db.get(AlertSettings, user_id)
    if row is None:
        row = AlertSettings(
            user_id=user_id,
            enabled=True,
            timezone="America/Toronto",
            max_per_hour=6,
            briefing_enabled=False,
            briefing_hour=8,
            briefing_weekdays_only=True,
        )
        db.add(row)
        await db.flush()
    return row


async def _rule_specs(
    db: AsyncSession, user_id: int
) -> tuple[list[RuleSpec], dict[int, Security], set[int]]:
    rules = (
        await db.scalars(
            select(AlertRule)
            .where(AlertRule.user_id == user_id, AlertRule.enabled.is_(True))
            .order_by(AlertRule.id)
        )
    ).all()
    specs: list[RuleSpec] = []
    secs: dict[int, Security] = {}
    profiles: set[int] = set()
    scope_cache: dict[int | None, list[Security]] = {}
    for r in rules:
        try:
            params = parse_params(r.kind, r.params)
        except ValueError:
            log.warning("Skipping alert rule %s with invalid settings", r.id)
            continue
        if isinstance(params, RatingChangeParams | ScoreCrossParams):
            try:
                prof = await resolve_profile(db, user_id, params.profile_id)
            except ProfileError:
                continue  # the model was deleted
            params = params.model_copy(update={"profile_id": prof.profile.id})
            profiles.add(prof.profile.id)
        if r.watchlist_id not in scope_cache:
            scope_cache[r.watchlist_id] = await watched(db, user_id, r.watchlist_id)
        scope = scope_cache[r.watchlist_id]
        secs.update({s.id: s for s in scope})
        specs.append(RuleSpec(r.id, r.kind, params, frozenset(s.id for s in scope)))
    return specs, secs, profiles


async def raise_alerts(db: AsyncSession, user_id: int, now: datetime) -> list[Candidate]:
    """Evaluate the user's rules and store new alerts (already-raised facts are skipped).
    Returns the alerts that are new."""
    settings = await get_settings_row(db, user_id)
    tz = zone(settings.timezone)
    today = local_today(now, tz)
    specs, secs, profiles = await _rule_specs(db, user_id)
    if not specs or not secs:
        return []
    days = max([r.params.days_ahead for r in specs if isinstance(r.params, EarningsParams)] or [1])
    inputs, _ = await load_inputs(db, list(secs.values()), sorted(profiles), now, today, days)
    candidates = evaluate_all(specs, inputs, now, today)
    return await store_candidates(db, user_id, candidates, now)


async def store_candidates(
    db: AsyncSession, user_id: int, candidates: Sequence[Candidate], now: datetime
) -> list[Candidate]:
    if not candidates:
        return []
    stmt = (
        insert(AlertEvent)
        .values(
            [
                {
                    "user_id": user_id,
                    "rule_id": c.rule_id,
                    "security_id": c.security_id,
                    "kind": c.kind,
                    "key": c.key[:200],
                    "title": c.title[:500],
                    "body": c.body,
                    "url": (c.url or "")[:1000] or None,
                    "available_at": c.available_at,
                    "created_at": now,
                    "status": "pending",
                }
                for c in candidates
            ]
        )
        .on_conflict_do_nothing(constraint="uq_alert_events_user_id_key")
        .returning(AlertEvent.key)
    )
    new_keys = set((await db.scalars(stmt)).all())
    await db.commit()
    return [c for c in candidates if c.key[:200] in new_keys]


# --- delivery ---------------------------------------------------------------------------


@dataclass
class DeliveryResult:
    sent: int = 0
    expired: int = 0
    failed: int = 0
    held: str | None = None
    error: str | None = None


async def deliver(
    db: AsyncSession,
    user_id: int,
    now: datetime,
    channel_factory: ChannelFactory = default_channel,
) -> DeliveryResult:
    """Send the user's pending alerts if delivery rules allow it now."""
    settings = await get_settings_row(db, user_id)
    rows = (
        await db.scalars(
            select(AlertEvent)
            .where(AlertEvent.user_id == user_id, AlertEvent.status == "pending")
            .order_by(AlertEvent.created_at, AlertEvent.id)
        )
    ).all()
    result = DeliveryResult()
    if not rows:
        return result
    by_id = {r.id: r for r in rows}
    sent_last_hour = await db.scalar(
        select(func.count(func.distinct(AlertEvent.sent_at))).where(
            AlertEvent.user_id == user_id,
            AlertEvent.status == "sent",
            AlertEvent.sent_at >= now - timedelta(hours=1),
        )
    )
    rules = DeliveryRules(
        enabled=settings.enabled,
        has_channel=bool(settings.discord_webhook_url),
        tz=zone(settings.timezone),
        quiet_start=settings.quiet_start,
        quiet_end=settings.quiet_end,
        max_per_hour=settings.max_per_hour,
    )
    pending = [
        PendingAlert(r.id, r.kind, r.title, r.body, r.url, r.created_at, r.attempts) for r in rows
    ]
    plan = plan_delivery(pending, now, rules, int(sent_last_hour or 0))
    for a in plan.expire:
        by_id[a.id].status = "failed" if a.attempts else "expired"
    result.expired = len(plan.expire)
    result.held = plan.held
    url = settings.discord_webhook_url
    if plan.send and url:
        try:
            await channel_factory(url).send(compose(plan.send))
        except ChannelError as exc:
            result.error = str(exc)[:300]
            settings.last_error = result.error
            for a in plan.send:
                by_id[a.id].attempts += 1
                by_id[a.id].error = result.error
            result.failed = len(plan.send)
        else:
            for a in plan.send:
                by_id[a.id].status = "sent"
                by_id[a.id].sent_at = now
                by_id[a.id].error = None
            settings.last_error = None
            result.sent = len(plan.send)
    await db.commit()
    return result


# --- briefing ---------------------------------------------------------------------------


async def briefing_text(
    db: AsyncSession, user_id: int, now: datetime, profile_id: int | None = None
) -> str:
    settings = await get_settings_row(db, user_id)
    tz = zone(settings.timezone)
    today = local_today(now, tz)
    try:
        prof = await resolve_profile(db, user_id, profile_id or settings.briefing_profile_id)
    except ProfileError:
        prof = await resolve_profile(db, user_id, None)
    secs = await watched(db, user_id, None)
    inputs, raw = await load_inputs(db, secs, [prof.profile.id], now, today)
    sym = {s.id: display_symbol(s.symbol, s.market) for s in secs}
    rows = raw.get(prof.profile.id, {})
    movers = []
    score_date: date | None = None
    for sid, pts in rows.items():
        cur = pts[0]
        score_date = max(score_date, cur.date) if score_date else cur.date
        movers.append(
            Mover(
                symbol=sym[sid],
                composite=cur.composite,
                rating=cur.rating,
                change_1d=cur.composite - pts[1].composite if len(pts) > 1 else None,
                change_5d=cur.composite - pts[5].composite if len(pts) > 5 else None,
                previous_rating=pts[1].rating if len(pts) > 1 else None,
            )
        )
    data = BriefingData(
        profile_name=prof.profile.name,
        score_date=score_date,
        watched=len(secs),
        movers=movers,
        earnings=inputs.earnings,
        news=inputs.news,
        insider_buys=inputs.insider_buys,
        pumps=[p for p in inputs.pumps if p.risk >= 0.5],
        sections=frozenset(settings.briefing_sections)
        if settings.briefing_sections is not None
        else None,
    )
    return build_briefing(data, now, today)


def briefing_due(settings: AlertSettings, now: datetime) -> bool:
    """Due from the chosen local hour for three hours (a missed run catches up); on
    weekdays only unless the user wants weekends too."""
    if not settings.briefing_enabled:
        return False
    local = now.astimezone(zone(settings.timezone))
    if settings.briefing_weekdays_only and local.weekday() >= 5:
        return False
    return settings.briefing_hour <= local.hour < settings.briefing_hour + 3


async def queue_briefing(db: AsyncSession, user_id: int, now: datetime) -> bool:
    """Store today's briefing as a pending alert (once per local day)."""
    settings = await get_settings_row(db, user_id)
    today = local_today(now, zone(settings.timezone))
    key = f"briefing:{today.isoformat()}"
    exists = await db.scalar(
        select(AlertEvent.id).where(AlertEvent.user_id == user_id, AlertEvent.key == key)
    )
    if exists is not None:
        return False
    text = await briefing_text(db, user_id, now)
    cand = Candidate(
        key=key,
        kind="briefing",
        rule_id=None,
        security_id=None,
        title=f"Daily briefing {today.isoformat()}",
        body=text,
        url=None,
        available_at=now,
    )
    return bool(await store_candidates(db, user_id, [cand], now))


# --- jobs -------------------------------------------------------------------------------


async def _alert_users(db: AsyncSession) -> list[int]:
    with_rules = select(AlertRule.user_id).where(AlertRule.enabled.is_(True))
    with_settings = select(AlertSettings.user_id)
    pending = select(AlertEvent.user_id).where(AlertEvent.status == "pending")
    ids = (await db.scalars(with_rules.union(with_settings, pending))).all()
    return sorted(set(ids))


async def run_alerts(
    db: AsyncSession,
    now: datetime | None = None,
    channel_factory: ChannelFactory = default_channel,
    user_ids: Sequence[int] | None = None,
) -> dict[str, object]:
    """Raise new alerts for every user with rules, queue due briefings, deliver."""
    now = now or datetime.now(UTC)
    users = list(user_ids) if user_ids is not None else await _alert_users(db)
    raised = sent = briefings = expired = 0
    errors: dict[int, str] = {}
    for uid in users:
        try:
            raised += len(await raise_alerts(db, uid, now))
            settings = await get_settings_row(db, uid)
            if briefing_due(settings, now) and await queue_briefing(db, uid, now):
                briefings += 1
            res = await deliver(db, uid, now, channel_factory)
        except Exception as exc:  # one user's problem must not stop the others
            await db.rollback()
            log.exception("Alerts failed for user %s", uid)
            errors[uid] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        sent += res.sent
        expired += res.expired
        if res.error:
            errors[uid] = res.error
    return {
        "users": len(users),
        "raised": raised,
        "briefings": briefings,
        "sent": sent,
        "expired": expired,
        "errors": errors,
    }


async def send_test(
    db: AsyncSession, user_id: int, channel_factory: ChannelFactory = default_channel
) -> None:
    """Send a test message straight away (ignores quiet hours). Raises ChannelError."""
    settings = await get_settings_row(db, user_id)
    if not settings.discord_webhook_url:
        raise ChannelError("No Discord webhook set.")
    now = datetime.now(UTC)
    msg = PendingAlert(0, "test", "StockScreener alerts are working.", None, None, now)
    await channel_factory(settings.discord_webhook_url).send(compose([msg]))


async def mark_all_read(db: AsyncSession, user_id: int) -> int:
    """Drop the user's pending alerts without sending them."""
    res = await db.execute(
        update(AlertEvent)
        .where(AlertEvent.user_id == user_id, AlertEvent.status == "pending")
        .values(status="expired")
    )
    await db.commit()
    return int(getattr(res, "rowcount", 0) or 0)
