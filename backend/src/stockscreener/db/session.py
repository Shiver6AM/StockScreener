"""Async database engine and session factory."""

from collections import defaultdict
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from stockscreener.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    settings = get_settings()
    if settings.app_env == "test":
        # Tests run each case in its own event loop; pooled connections can't cross loops.
        return create_async_engine(settings.database_url, poolclass=NullPool)
    return create_async_engine(settings.database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


def reset_engine_cache() -> None:
    """Forget the cached engine (used by tests after changing settings)."""
    get_sessionmaker.cache_clear()
    get_engine.cache_clear()


async def rollback_and_reload(db: AsyncSession, objects: Iterable[Any]) -> None:
    """Roll back, then reload `objects` so their attributes can still be read.

    A rollback expires every object in the session, and an async session can't load an
    expired attribute on access (it raises MissingGreenlet). Loops that roll back one failed
    item and carry on with the rest must reload what they still use: one query per model.
    """
    await db.rollback()
    ids: dict[type, set[Any]] = defaultdict(set)
    for obj in objects:
        state = inspect(obj)
        if state.persistent and state.identity is not None:
            ids[type(obj)].add(state.identity[0])
    for cls, keys in ids.items():
        pk: Any = inspect(cls).primary_key[0]
        key_list = list(keys)
        for i in range(0, len(key_list), 1000):
            await db.execute(select(cls).where(pk.in_(key_list[i : i + 1000])))
