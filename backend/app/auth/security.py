"""Password hashing (scrypt, stdlib) and JWT access tokens."""

import base64
import hashlib
import hmac
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.config import get_settings

ROLES = ("viewer", "responder", "admin")  # each role includes the ones before it

# scrypt parameters: ~16 MiB memory per hash; slow enough to resist brute force
_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, digest_b64 = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(
        password.encode(), salt=base64.b64decode(salt_b64), n=_N, r=_R, p=_P, dklen=32
    )
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))  # constant time


def create_token(username: str, role: str) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {
        "sub": username,
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=s.jwt_ttl_min),
    }
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict[str, Any]:
    """Raises jwt.PyJWTError on bad signature, expiry, or malformed token."""
    return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])  # pinned alg


def role_at_least(role: str, minimum: str) -> bool:
    return role in ROLES and ROLES.index(role) >= ROLES.index(minimum)
