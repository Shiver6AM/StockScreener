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


class _LockRedis(_FakeRedis):
    async def set(self, key: str, value: str, **kw: Any) -> bool:
        if kw.get("nx") and key in self.data:
            return False
        self.data[key] = value
        return True

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)


async def test_bootstrap_lock_prevents_duplicates_and_is_released(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from stockscreener.constants import BOOTSTRAP_LOCK_KEY
    from stockscreener.workers import jobs

    calls: list[int] = []

    async def fake_inner(ctx: dict[str, Any]) -> dict[str, Any]:
        calls.append(1)
        if len(calls) == 1:
            # while the first one runs, a second bootstrap must skip
            second = await jobs.bootstrap(ctx)
            assert second == {"skipped": "another bootstrap is already running"}
        return {"ran": True}

    monkeypatch.setattr(jobs, "_bootstrap", fake_inner)
    redis = _LockRedis()
    assert await jobs.bootstrap({"redis": redis}) == {"ran": True}
    assert calls == [1]  # the nested call skipped without running
    assert BOOTSTRAP_LOCK_KEY not in redis.data  # released, so the next start runs again
    assert await jobs.bootstrap({"redis": redis}) == {"ran": True}
    assert await jobs.bootstrap({}) == {"ran": True}  # CLI: no lock needed
