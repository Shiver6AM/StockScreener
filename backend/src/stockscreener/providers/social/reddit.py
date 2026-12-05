"""Reddit: the official Data API (OAuth, app-only) when keys are set, else the public RSS
feeds Reddit publishes for every subreddit.

API: free for personal, non-commercial use with an app Reddit has approved; limit 100
requests a minute per app (we wait 1 s between calls). RSS: no keys, but no votes or account
details; we wait 6 s between feeds and fetch each community at most once every 10 minutes.
Both send a descriptive User-Agent, as Reddit asks.
"""

import re
import time
from typing import Any

import httpx

from stockscreener.config import get_settings
from stockscreener.providers.base import ProviderError, RateLimiter, with_retries
from stockscreener.social.posts import (
    AuthorInfo,
    RawPost,
    parse_reddit_listing,
    parse_reddit_rss,
    parse_user_about,
)

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"  # noqa: S105 - a URL
API = "https://oauth.reddit.com"
RSS = "https://www.reddit.com/r/{community}/new/.rss?limit={limit}"
CACHE_SECONDS = 600
COMMUNITY = re.compile(r"^[A-Za-z0-9_]{2,21}$")
HANDLE = re.compile(r"^[A-Za-z0-9_-]{3,20}$")


def valid_community(name: str) -> bool:
    return bool(COMMUNITY.match(name))


def resolve_mode() -> str:
    s = get_settings()
    if s.reddit_mode != "auto":
        return s.reddit_mode
    has_keys = bool(s.reddit_client_id and s.reddit_client_secret)
    return "api" if has_keys else "rss"


class RedditProvider:
    platform = "reddit"

    def __init__(
        self,
        mode: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        s = get_settings()
        self.mode = mode or resolve_mode()
        if self.mode == "api" and not (s.reddit_client_id and s.reddit_client_secret):
            raise ProviderError("REDDIT_MODE=api needs REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET")
        self._client_id = s.reddit_client_id
        self._secret = s.reddit_client_secret.get_secret_value() if s.reddit_client_secret else ""
        self._headers = {"User-Agent": s.reddit_user_agent}
        self._client = client
        self._limiter = RateLimiter(1.0 if self.mode == "api" else 6.0)
        self._token: tuple[str, float] | None = None
        self._cache: dict[str, tuple[float, list[RawPost]]] = {}
        self.requests = 0

    async def _get(self, url: str, **kw: Any) -> httpx.Response:
        async def call() -> httpx.Response:
            await self._limiter.wait()
            self.requests += 1
            if self._client is not None:
                r = await self._client.request(url=url, **kw)
            else:
                async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                    r = await c.request(url=url, **kw)
            r.raise_for_status()
            return r

        return await with_retries(call, attempts=3, base_delay=5, what="Reddit")

    async def _auth(self) -> dict[str, str]:
        if self._token is None or self._token[1] < time.monotonic() + 60:
            r = await self._get(
                TOKEN_URL,
                method="POST",
                data={"grant_type": "client_credentials"},
                auth=(self._client_id, self._secret),
                headers=self._headers,
            )
            body = r.json()
            if "access_token" not in body:
                raise ProviderError(f"Reddit sign-in failed: {str(body)[:150]}")
            self._token = (
                body["access_token"],
                time.monotonic() + float(body.get("expires_in", 3600)),
            )
        return {**self._headers, "Authorization": f"bearer {self._token[0]}"}

    async def community_posts(self, community: str, limit: int = 100) -> list[RawPost]:
        if not valid_community(community):
            raise ProviderError(f"Not a valid subreddit name: {community!r}")
        hit = self._cache.get(community.lower())
        if hit and hit[0] > time.monotonic():
            return hit[1]
        limit = max(1, min(limit, 100))
        if self.mode == "api":
            r = await self._get(
                f"{API}/r/{community}/new",
                method="GET",
                params={"limit": limit, "raw_json": 1},
                headers=await self._auth(),
            )
            posts = parse_reddit_listing(r.json(), community)
        elif self.mode == "rss":
            r = await self._get(
                RSS.format(community=community, limit=limit),
                method="GET",
                headers={**self._headers, "Accept": "application/atom+xml"},
            )
            try:
                posts = parse_reddit_rss(r.content, community)
            except Exception as exc:
                raise ProviderError(f"Reddit feed unreadable ({exc.__class__.__name__})") from exc
        else:
            raise ProviderError("Reddit is switched off (REDDIT_MODE=off)")
        self._cache[community.lower()] = (time.monotonic() + CACHE_SECONDS, posts)
        return posts

    async def author_info(self, handle: str) -> AuthorInfo | None:
        if self.mode != "api" or not HANDLE.match(handle):
            return None
        r = await self._get(f"{API}/user/{handle}/about", method="GET", headers=await self._auth())
        return parse_user_about(r.json())
