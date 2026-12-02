"""Minimal admin notifications. Full per-user alerting arrives in Phase 7."""

import logging

import httpx

from stockscreener.config import get_settings

log = logging.getLogger(__name__)


async def notify_admin(message: str) -> bool:
    """Post to the admin Discord webhook if configured. Never raises."""
    webhook = get_settings().discord_admin_webhook_url
    if webhook is None or not webhook.get_secret_value():
        log.warning("Admin notice (no Discord webhook configured): %s", message)
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(webhook.get_secret_value(), json={"content": message})
            resp.raise_for_status()
    except httpx.HTTPError:
        log.exception("Failed to send Discord admin notice")
        return False
    return True
