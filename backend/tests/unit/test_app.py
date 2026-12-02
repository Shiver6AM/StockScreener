from typing import Any

import httpx

from stockscreener import DISCLAIMER
from stockscreener.api.main import create_app
from stockscreener.constants import WORKER_HEARTBEAT_KEY
from stockscreener.workers.jobs import heartbeat


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://t")


async def test_root_shows_disclaimer() -> None:
    async with _client() as c:
        r = await c.get("/")
    assert r.status_code == 200
    assert r.json()["disclaimer"] == DISCLAIMER


async def test_protected_endpoints_need_login() -> None:
    async with _client() as c:
        assert (await c.get("/auth/me")).status_code == 401
        assert (await c.get("/system/resources")).status_code == 401
        assert (await c.post("/auth/logout")).status_code == 401


async def test_openapi_lists_routes() -> None:
    async with _client() as c:
        paths = (await c.get("/openapi.json")).json()["paths"]
    assert {"/health", "/auth/login", "/auth/logout", "/auth/me"} <= set(paths)


class _FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def set(self, key: str, value: str, **_: Any) -> bool:
        self.data[key] = value
        return True


async def test_heartbeat_writes_timestamp() -> None:
    fake = _FakeRedis()
    ts = await heartbeat({"redis": fake})
    assert fake.data[WORKER_HEARTBEAT_KEY] == ts
