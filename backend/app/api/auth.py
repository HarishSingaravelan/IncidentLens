from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Viewer
from app.auth.security import ROLES, create_token, hash_password, verify_password
from app.config import get_settings
from app.db import SessionLocal, get_session
from app.models import User
from app.redis_client import redis

router = APIRouter(prefix="/auth", tags=["auth"])
log = structlog.get_logger()
Session = Annotated[AsyncSession, Depends(get_session)]

# verified against when the user doesn't exist, so response time doesn't reveal usernames
_DUMMY_HASH = hash_password("timing-equaliser")


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    username: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, session: Session) -> TokenOut:
    ip = request.client.host if request.client else "?"
    key = f"login:attempts:{body.username.lower()}:{ip}"
    attempts = await redis.incr(key)
    if attempts == 1:
        await redis.expire(key, 60)
    if attempts > get_settings().login_attempts_per_min:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many login attempts")

    user = await session.scalar(select(User).where(User.username == body.username))
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok:
        log.warning("login_failed", username=body.username, ip=ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid username or password")
    await redis.delete(key)
    return TokenOut(
        access_token=create_token(user.username, user.role),
        user=UserOut(username=user.username, role=user.role),
    )


@router.get("/me", response_model=UserOut)
async def me(user: Viewer) -> UserOut:
    return UserOut(username=user.username, role=user.role)


async def bootstrap_users() -> None:
    """Create users from BOOTSTRAP_USERS ("name:password:role,...") if they don't exist."""
    spec = get_settings().bootstrap_users.strip()
    if not spec:
        return
    async with SessionLocal() as session, session.begin():
        for item in spec.split(","):
            try:
                username, password, role = (p.strip() for p in item.split(":"))
            except ValueError:
                log.error("bootstrap_user_malformed", item=item.split(":")[0])
                continue
            if role not in ROLES:
                log.error("bootstrap_user_bad_role", username=username, role=role)
                continue
            exists = await session.scalar(select(User.id).where(User.username == username))
            if not exists:
                session.add(
                    User(username=username, password_hash=hash_password(password), role=role)
                )
                log.info("bootstrap_user_created", username=username, role=role)
