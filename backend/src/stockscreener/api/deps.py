from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.config import get_settings
from stockscreener.db.models import User
from stockscreener.db.session import get_sessionmaker

_bearer = HTTPBearer(auto_error=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]
BearerCreds = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not logged in or session expired.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_token(creds: BearerCreds) -> str:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauthorized()
    return creds.credentials


Token = Annotated[str, Depends(get_token)]


async def owner_account(db: AsyncSession) -> User | None:
    """The account used while sign-in is off: the first admin (else the first user)."""
    user: User | None = await db.scalar(
        select(User).order_by(User.is_admin.desc(), User.id).limit(1)
    )
    return user


async def get_current_user(db: DbSession, creds: BearerCreds) -> User:
    if creds is not None and creds.scheme.lower() == "bearer":
        user = await auth.user_for_token(db, creds.credentials)
        if user is not None:
            return user
    if get_settings().auth_disabled:
        owner = await owner_account(db)
        if owner is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign-in is off, but there's no account yet: run create-user first.",
            )
        return owner
    raise _unauthorized()


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_admin_user(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only.")
    return user


AdminUser = Annotated[User, Depends(get_admin_user)]
