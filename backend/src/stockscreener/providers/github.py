"""GitHub contents API: read and commit one JSON file in a repository (ADR 0021).

Used to put Autopilot's review file in the owner's private repository, where a scheduled
reviewer reads it. Needs a fine-grained token limited to that repository with
"Contents: read and write" (`REVIEW_GITHUB_TOKEN`). Free; well within GitHub's limits
(a few requests a day).
"""

import base64
import json
from typing import Any

import httpx

from stockscreener.providers.base import USER_AGENT, ProviderError, RateLimiter, with_retries

API = "https://api.github.com"


class GitHubFiles:
    name = "github"

    def __init__(
        self,
        repo: str,
        token: str,
        branch: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if repo.count("/") != 1:
            raise ValueError("repo must be owner/name")
        self.repo, self.branch = repo, branch
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        self._transport = transport
        self._limiter = RateLimiter(1.0)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=30, headers=self._headers, transport=self._transport)

    def _url(self, path: str) -> str:
        return f"{API}/repos/{self.repo}/contents/{path}"

    async def _get(self, path: str) -> dict[str, Any] | None:
        async def call() -> dict[str, Any] | None:
            await self._limiter.wait()
            params = {"ref": self.branch} if self.branch else None
            async with self._client() as c:
                r = await c.get(self._url(path), params=params)
                if r.status_code == 404:  # no file yet (or an empty repository)
                    return None
                r.raise_for_status()
                data: dict[str, Any] = r.json()
                return data

        return await with_retries(call, what="GitHub read")

    async def is_private(self) -> bool:
        async def call() -> bool:
            await self._limiter.wait()
            async with self._client() as c:
                r = await c.get(f"{API}/repos/{self.repo}")
                r.raise_for_status()
                return bool(r.json().get("private"))

        return await with_retries(call, what="GitHub repository check")

    async def read_json(self, path: str) -> dict[str, Any] | None:
        meta = await self._get(path)
        if meta is None:
            return None
        try:
            data: dict[str, Any] = json.loads(base64.b64decode(meta["content"]))
        except (KeyError, ValueError) as exc:
            raise ProviderError("Unexpected GitHub file contents") from exc
        return data

    async def write_json(self, path: str, data: Any, message: str) -> None:
        meta = await self._get(path)
        text = json.dumps(data, indent=1, allow_nan=False, default=str) + "\n"
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(text.encode()).decode(),
        }
        if meta is not None:
            body["sha"] = meta["sha"]
        if self.branch:
            body["branch"] = self.branch

        async def call() -> None:
            await self._limiter.wait()
            async with self._client() as c:
                r = await c.put(self._url(path), json=body)
                r.raise_for_status()

        await with_retries(call, what="GitHub write")
