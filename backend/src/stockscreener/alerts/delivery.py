"""When and how pending alerts go out (pure): quiet hours, a per-hour limit on messages,
expiry, and turning alerts into Discord-sized messages."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stockscreener.alerts.rules import EMOJI

DISCLAIMER = "_Personal research tool, not investment advice._"
MESSAGE_LIMIT = 1900  # Discord allows 2000 characters per message
MAX_PER_DELIVERY = 25  # alerts in one delivery; the rest wait for the next run
MAX_ATTEMPTS = 5  # failed sends before an alert is given up
MAX_AGE = timedelta(hours=24)  # older alerts expire instead of arriving late
BRIEFING_MAX_AGE = timedelta(hours=12)
# sent as their own text, like a letter: the daily briefing and Autopilot's summaries
WHOLE_TEXT = frozenset({"briefing", "autopilot"})


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("America/Toronto")


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def local_today(now: datetime, tz: ZoneInfo) -> date:
    return now.astimezone(tz).date()


def in_quiet_hours(now: datetime, tz: ZoneInfo, start: time | None, end: time | None) -> bool:
    """True inside [start, end) local time. A window can wrap midnight (22:00-07:00)."""
    if start is None or end is None or start == end:
        return False
    t = now.astimezone(tz).time().replace(tzinfo=None)
    if start < end:
        return start <= t < end
    return t >= start or t < end


@dataclass(frozen=True)
class PendingAlert:
    id: int
    kind: str
    title: str
    body: str | None
    url: str | None
    created_at: datetime
    attempts: int = 0


@dataclass(frozen=True)
class DeliveryRules:
    enabled: bool
    has_channel: bool
    tz: ZoneInfo
    quiet_start: time | None
    quiet_end: time | None
    max_per_hour: int


@dataclass
class DeliveryPlan:
    send: list[PendingAlert] = field(default_factory=list)
    expire: list[PendingAlert] = field(default_factory=list)
    held: str | None = None  # why nothing is sent now (quiet hours, limit, no webhook...)


def plan_delivery(
    pending: Sequence[PendingAlert], now: datetime, rules: DeliveryRules, sent_last_hour: int
) -> DeliveryPlan:
    """Which pending alerts to send now and which to expire. `sent_last_hour` counts the
    deliveries (messages) of the past hour."""
    plan = DeliveryPlan()
    live: list[PendingAlert] = []
    for a in sorted(pending, key=lambda a: a.created_at):
        max_age = BRIEFING_MAX_AGE if a.kind in WHOLE_TEXT else MAX_AGE
        if now - a.created_at > max_age or a.attempts >= MAX_ATTEMPTS:
            plan.expire.append(a)
        else:
            live.append(a)
    if not live:
        return plan
    if not rules.enabled:
        plan.held = "alerts are switched off"
    elif not rules.has_channel:
        plan.held = "no Discord webhook set"
    elif in_quiet_hours(now, rules.tz, rules.quiet_start, rules.quiet_end):
        plan.held = "quiet hours"
    elif sent_last_hour >= rules.max_per_hour:
        plan.held = "hourly message limit reached"
    else:
        plan.send = live[:MAX_PER_DELIVERY]
    return plan


def _line(a: PendingAlert) -> str:
    parts = [f"{EMOJI.get(a.kind, '•')} {a.title}"]
    if a.body:
        parts.append(f"> {a.body}")
    if a.url:
        parts.append(f"<{a.url}>")  # angle brackets: no link preview
    return "\n".join(parts)


def chunk(blocks: Sequence[str], limit: int = MESSAGE_LIMIT, footer: str = DISCLAIMER) -> list[str]:
    """Join text blocks into messages under Discord's limit, each ending with the footer."""
    room = limit - len(footer) - 2
    messages: list[str] = []
    cur = ""
    for b in blocks:
        b = b if len(b) <= room else b[: room - 1] + "…"
        if cur and len(cur) + 2 + len(b) > room:
            messages.append(cur)
            cur = b
        else:
            cur = f"{cur}\n\n{b}" if cur else b
    if cur:
        messages.append(cur)
    return [f"{m}\n\n{footer}" for m in messages]


def compose(alerts: Sequence[PendingAlert]) -> list[str]:
    """Discord messages for a batch of alerts. A briefing or Autopilot summary is sent as its
    own text."""
    blocks: list[str] = []
    for a in alerts:
        if a.kind in WHOLE_TEXT:
            blocks.extend((a.body or a.title).split("\n\n"))
        else:
            blocks.append(_line(a))
    return chunk(blocks)
