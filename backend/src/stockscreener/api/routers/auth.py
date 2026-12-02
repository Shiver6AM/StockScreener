from fastapi import APIRouter, HTTPException, status

from stockscreener import auth
from stockscreener.api.deps import CurrentUser, DbSession, Token
from stockscreener.api.schemas import LoginRequest, LoginResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
async def login(body: LoginRequest, db: DbSession) -> LoginResponse:
    user = await auth.authenticate(db, body.email, body.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong email or password."
        )
    token, session = await auth.create_session(db, user)
    return LoginResponse(
        token=token, expires_at=session.expires_at, user=UserOut.model_validate(user)
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(db: DbSession, token: Token) -> None:
    await auth.revoke_session(db, token)


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
