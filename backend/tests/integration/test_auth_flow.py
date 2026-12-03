from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.db.models import User, UserSession

PASSWORD = "a-long-test-password"


async def _make_user(db: AsyncSession, email: str = "me@example.com", admin: bool = False) -> User:
    return await auth.create_user(
        db, email=email, display_name="Me", password=PASSWORD, is_admin=admin
    )


async def _login(client: httpx.AsyncClient, email: str = "me@example.com") -> str:
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return str(r.json()["token"])


async def test_login_me_logout(db: AsyncSession, client: httpx.AsyncClient) -> None:
    await _make_user(db)
    token = await _login(client, "  ME@example.com ")
    headers = {"Authorization": f"Bearer {token}"}

    me = await client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "me@example.com"

    stored = await db.scalar(select(UserSession.token_hash))
    assert stored == auth.hash_token(token)  # only the hash is stored

    assert (await client.post("/auth/logout", headers=headers)).status_code == 204
    assert (await client.get("/auth/me", headers=headers)).status_code == 401


async def test_wrong_password_and_unknown_user(db: AsyncSession, client: httpx.AsyncClient) -> None:
    await _make_user(db)
    bad = await client.post("/auth/login", json={"email": "me@example.com", "password": "nope"})
    assert bad.status_code == 401
    unknown = await client.post("/auth/login", json={"email": "x@example.com", "password": "nope"})
    assert unknown.status_code == 401


async def test_expired_session_rejected(db: AsyncSession, client: httpx.AsyncClient) -> None:
    await _make_user(db)
    token = await _login(client)
    await db.execute(
        update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_inactive_user_rejected(db: AsyncSession, client: httpx.AsyncClient) -> None:
    user = await _make_user(db)
    token = await _login(client)
    await db.execute(update(User).where(User.id == user.id).values(is_active=False))
    await db.commit()
    assert (
        await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401
    r = await client.post("/auth/login", json={"email": "me@example.com", "password": PASSWORD})
    assert r.status_code == 401


async def test_create_user_validation(db: AsyncSession) -> None:
    await _make_user(db)
    with pytest.raises(auth.UserError, match="already exists"):
        await _make_user(db, email="ME@example.com")
    with pytest.raises(auth.UserError, match="at least"):
        await auth.create_user(db, email="b@example.com", display_name="B", password="short")
    with pytest.raises(auth.UserError, match="invalid"):
        await auth.create_user(db, email="nope", display_name="B", password=PASSWORD)


async def test_sign_in_parked(
    db: AsyncSession, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stockscreener.config import get_settings

    monkeypatch.setattr(get_settings(), "auth_disabled", True)
    none_yet = await client.get("/auth/me")
    assert none_yet.status_code == 401 and "create-user" in none_yet.json()["detail"]
    await _make_user(db, "first@example.com")
    await _make_user(db, "boss@example.com", admin=True)
    me = await client.get("/auth/me")
    assert me.status_code == 200 and me.json()["email"] == "boss@example.com"  # the admin
    assert (await client.get("/watchlists")).status_code == 200
    # a real token still means that user
    token = await _login(client, "first@example.com")
    who = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert who.json()["email"] == "first@example.com"
    # turned back on: no token, no access
    monkeypatch.setattr(get_settings(), "auth_disabled", False)
    assert (await client.get("/auth/me")).status_code == 401
