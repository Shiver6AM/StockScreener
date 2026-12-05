"""Where alerts are delivered. Discord webhooks now (each user sets their own); other
channels (push, email) can implement `AlertChannel` later."""

import asyncio
import re
from collections.abc import Sequence
from typing import Protocol

import httpx

# https://discord.com/api/webhooks/<id>/<token> (also the older discordapp.com and the
# ptb/canary client hosts)
_WEBHOOK = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d+/[\w-]+$"
)


class ChannelError(Exception):
    pass


class AlertChannel(Protocol):
    async def send(self, messages: Sequence[str]) -> None:
        """Deliver each message in order; raise ChannelError if one can't be sent."""
        ...


def valid_discord_webhook(url: str) -> bool:
    return bool(_WEBHOOK.match(url.strip()))


def mask_webhook(url: str | None) -> str | None:
    """Show which webhook is set without revealing its token."""
    if not url:
        return None
    m = re.search(r"/webhooks/(\d+)/", url)
    return f"Discord webhook …{m.group(1)[-4:]}" if m else "Discord webhook"


class DiscordWebhookChannel:
    """Posts plain messages to a Discord webhook. Waits and retries once when Discord asks
    us to slow down (HTTP 429). Mentions are disabled so a headline can't ping anyone."""

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient | None = None,
        pause: float = 0.5,
        max_wait: float = 30.0,
    ) -> None:
        if not valid_discord_webhook(url):
            raise ChannelError("not a Discord webhook URL")
        self.url = url.strip()
        self._client = client
        self.pause = pause
        self.max_wait = max_wait

    async def _post(self, client: httpx.AsyncClient, content: str) -> None:
        payload = {"content": content, "allowed_mentions": {"parse": []}}
        for attempt in range(2):
            try:
                resp = await client.post(self.url, json=payload)
            except httpx.HTTPError as exc:
                raise ChannelError(f"Discord unreachable: {type(exc).__name__}") from exc
            if resp.status_code == 429 and attempt == 0:
                try:
                    wait = float(resp.json().get("retry_after", 1.0))
                except ValueError:
                    wait = 1.0
                await asyncio.sleep(min(max(wait, 0.0), self.max_wait))
                continue
            if resp.status_code in (401, 403, 404):
                raise ChannelError(
                    f"Discord rejected the webhook (HTTP {resp.status_code}); it may have "
                    "been deleted"
                )
            if resp.status_code >= 400:
                raise ChannelError(f"Discord error HTTP {resp.status_code}")
            return
        raise ChannelError("Discord rate limit")

    async def send(self, messages: Sequence[str]) -> None:
        if self._client is not None:
            await self._send_all(self._client, messages)
            return
        async with httpx.AsyncClient(timeout=15) as client:
            await self._send_all(client, messages)

    async def _send_all(self, client: httpx.AsyncClient, messages: Sequence[str]) -> None:
        for i, m in enumerate(messages):
            if i:
                await asyncio.sleep(self.pause)  # stay well under Discord's 5-per-2s limit
            await self._post(client, m)
