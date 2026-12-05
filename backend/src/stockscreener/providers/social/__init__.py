"""Social platform adapters. Each implements `SocialProvider`; Reddit is the only one so far
(StockTwits closed new API sign-ups, X/Facebook/Instagram have no free access)."""

from typing import Protocol

from stockscreener.social.posts import AuthorInfo, RawPost


class SocialProvider(Protocol):
    platform: str
    mode: str  # how it fetches, shown on the status page (e.g. "api", "rss")
    requests: int

    async def community_posts(self, community: str, limit: int) -> list[RawPost]:
        """Newest posts of a community (raises ProviderError)."""
        ...

    async def author_info(self, handle: str) -> AuthorInfo | None:
        """Account age and karma, or None when this mode can't tell."""
        ...
