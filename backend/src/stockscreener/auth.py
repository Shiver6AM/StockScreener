"""Users, password hashing and login sessions."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import User, UserSession

_hasher = PasswordHasher()
# Verified against when the email is unknown, so response time doesn't reveal valid emails.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


class UserError(ValueError):
    """Invalid input when creating or changing a user."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_user(
    db: AsyncSession,
    *,
    email: str,
    display_name: str,
    password: str,
    is_admin: bool = False,
) -> User:
    settings = get_settings()
    email = normalize_email(email)
    if "@" not in email:
        raise UserError("Email address looks invalid.")
    if len(password) < settings.min_password_length:
        raise UserError(f"Password must be at least {settings.min_password_length} characters.")
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise UserError(f"A user with email {email} already exists.")
    user = User(
        email=email,
        display_name=display_name.strip() or email,
        password_hash=hash_password(password),
        is_admin=is_admin,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    user = await db.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None:
        verify_password(_DUMMY_HASH, password)
        return None
    if not user.is_active or not verify_password(user.password_hash, password):
        return None
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return user


async def create_session(db: AsyncSession, user: User) -> tuple[str, UserSession]:
    """Create a login session; returns (plain token for the client, stored session)."""
    token = generate_token()
    now = datetime.now(UTC)
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=now + timedelta(hours=get_settings().session_ttl_hours),
    )
    user.last_login_at = now
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return token, session


async def user_for_token(db: AsyncSession, token: str) -> User | None:
    now = datetime.now(UTC)
    stmt = (
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == hash_token(token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            User.is_active.is_(True),
        )
    )
    return await db.scalar(stmt)


async def revoke_session(db: AsyncSession, token: str) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_token(token), UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await db.commit()
