"""Paper trading (Phase 7): simulated accounts, orders, portfolio, performance, journal.
Nothing here places a real order (rule 8)."""

from collections.abc import Awaitable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.backtest.config import StrategyConfig, default_strategy
from stockscreener.paper import service
from stockscreener.paper.service import AccountSettings, PaperError

router = APIRouter(prefix="/paper", tags=["paper"])


async def _guard[T](aw: Awaitable[T]) -> T:
    try:
        return await aw
    except PaperError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg else 422
        raise HTTPException(status_code=code, detail=msg) from exc


class AccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    paused: bool | None = None
    mode: Literal["manual", "auto"] | None = None
    profile_id: int | None = None
    strategy: StrategyConfig | None = None
    universe: str | None = None
    watchlist_id: int | None = None


class OrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    side: Literal["buy", "sell"]
    quantity: float | None = Field(default=None, gt=0)  # sells: None = all shares
    note: str | None = Field(default=None, max_length=5000)


class JournalBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=20000)
    account_id: int | None = None
    symbol: str | None = Field(default=None, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=20)


class JournalPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=20000)
    tags: list[str] | None = Field(default=None, max_length=20)


@router.get("/strategy-defaults")
async def strategy_defaults(user: CurrentUser) -> dict[str, Any]:
    return {h: default_strategy(h).model_dump() for h in ("swing", "long_term")}


@router.get("/accounts")
async def list_accounts(db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    out = []
    for a in await service.list_accounts(db, user.id):
        v = await service.account_view(db, user.id, a.id)
        out.append(
            {
                **service.account_out(a),
                "equity": v["equity"],
                "total_return_pct": v["total_return_pct"],
                "positions": len(v["positions"]),
                "sell_flags": sum(1 for p in v["positions"] if p["sell_flag"]),
            }
        )
    return out


@router.post("/accounts", status_code=status.HTTP_201_CREATED)
async def create_account(db: DbSession, user: CurrentUser, body: AccountSettings) -> dict[str, Any]:
    acct = await _guard(service.create_account(db, user.id, body))
    return service.account_out(acct)


@router.get("/accounts/{account_id}")
async def get_account(db: DbSession, user: CurrentUser, account_id: int) -> dict[str, Any]:
    return await _guard(service.account_view(db, user.id, account_id))


@router.patch("/accounts/{account_id}")
async def patch_account(
    db: DbSession, user: CurrentUser, account_id: int, body: AccountPatch
) -> dict[str, Any]:
    if body.universe is not None and body.universe not in service.UNIVERSES:
        raise HTTPException(status_code=422, detail="Unknown list.")
    acct = await _guard(
        service.update_account(db, user.id, account_id, **body.model_dump(exclude_unset=True))
    )
    return service.account_out(acct)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(db: DbSession, user: CurrentUser, account_id: int) -> None:
    await _guard(service.delete_account(db, user.id, account_id))


@router.post("/accounts/{account_id}/run")
async def run_account(db: DbSession, user: CurrentUser, account_id: int) -> dict[str, Any]:
    """Process any finished sessions now (normally done after the nightly scores)."""
    acct = await _guard(service.get_account(db, user.id, account_id))
    rep = await service.process_account(db, acct)
    return {
        "sessions": rep.sessions,
        "fills": rep.fills,
        "rejected": rep.rejected,
        "decisions": rep.decisions,
        "waiting_for": rep.waiting_for,
    }


@router.get("/accounts/{account_id}/orders")
async def orders(
    db: DbSession, user: CurrentUser, account_id: int, limit: int = Query(200, ge=1, le=2000)
) -> list[dict[str, Any]]:
    return await _guard(service.orders_view(db, user.id, account_id, limit))


@router.post("/accounts/{account_id}/orders", status_code=status.HTTP_201_CREATED)
async def place_order(
    db: DbSession, user: CurrentUser, account_id: int, body: OrderBody
) -> dict[str, Any]:
    o = await _guard(
        service.place_order(
            db, user.id, account_id, body.symbol, body.side, body.quantity, body.note
        )
    )
    return {"id": o.id, "status": o.status, "created_at": o.created_at.isoformat()}


@router.delete("/orders/{order_id}")
async def cancel_order(db: DbSession, user: CurrentUser, order_id: int) -> dict[str, Any]:
    o = await _guard(service.cancel_order(db, user.id, order_id))
    return {"id": o.id, "status": o.status}


@router.get("/accounts/{account_id}/performance")
async def performance(db: DbSession, user: CurrentUser, account_id: int) -> dict[str, Any]:
    return await _guard(service.performance(db, user.id, account_id))


@router.get("/journal")
async def journal(
    db: DbSession,
    user: CurrentUser,
    account_id: int | None = None,
    limit: int = Query(200, ge=1, le=2000),
) -> list[dict[str, Any]]:
    return await service.journal(db, user.id, account_id, limit)


@router.post("/journal", status_code=status.HTTP_201_CREATED)
async def add_journal(db: DbSession, user: CurrentUser, body: JournalBody) -> dict[str, Any]:
    j = await _guard(
        service.add_journal(
            db, user.id, body.title, body.body, body.account_id, body.symbol, body.tags
        )
    )
    return {"id": j.id}


@router.patch("/journal/{entry_id}")
async def patch_journal(
    db: DbSession, user: CurrentUser, entry_id: int, body: JournalPatch
) -> dict[str, Any]:
    j = await _guard(
        service.update_journal(db, user.id, entry_id, body.title, body.body, body.tags)
    )
    return {"id": j.id}


@router.delete("/journal/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_journal(db: DbSession, user: CurrentUser, entry_id: int) -> None:
    await _guard(service.delete_journal(db, user.id, entry_id))
