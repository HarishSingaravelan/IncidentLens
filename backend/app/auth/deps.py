"""FastAPI dependencies: who is calling, and are they allowed to."""

import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.security import ROLES, decode_token, role_at_least
from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    username: str
    role: str


LOCAL_ADMIN = Principal("local", "admin")  # when AUTH_ENABLED=false (local dev, tests)


async def current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if not get_settings().auth_enabled:
        return LOCAL_ADMIN
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "not authenticated", {"WWW-Authenticate": "Bearer"}
        )
    try:
        claims = decode_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "invalid or expired token", {"WWW-Authenticate": "Bearer"}
        ) from None
    if claims.get("role") not in ROLES:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")
    return Principal(str(claims["sub"]), str(claims["role"]))


def require(minimum: str) -> Callable[..., Awaitable[Principal]]:
    async def dep(user: Annotated[Principal, Depends(current_user)]) -> Principal:
        if not role_at_least(user.role, minimum):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires role {minimum}")
        return user

    return dep


Viewer = Annotated[Principal, Depends(require("viewer"))]
Responder = Annotated[Principal, Depends(require("responder"))]
Admin = Annotated[Principal, Depends(require("admin"))]


async def machine_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    """Machine-to-machine endpoints (Alertmanager, deploy pipeline): a shared key if one is
    configured. They can't do an interactive login, so they don't use JWTs."""
    expected = get_settings().ingest_api_key
    if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid API key")


MachineKey = Annotated[None, Depends(machine_key)]
