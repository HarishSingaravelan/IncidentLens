import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient

from app.api import auth as auth_api
from app.auth import deps, security
from app.config import get_settings
from app.redis_client import redis

SETTINGS = get_settings().model_copy(
    update={
        "auth_enabled": True,
        "jwt_secret": "test-secret-0123456789abcdef0123456789",
        "bootstrap_users": "ada:pw-viewer:viewer,bob:pw-responder:responder,cy:pw-admin:admin",
        "login_attempts_per_min": 3,
    }
)


@pytest.fixture
async def auth_on(db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    for mod in (deps, security, auth_api):
        monkeypatch.setattr(mod, "get_settings", lambda: SETTINGS)
    await redis.flushdb()
    await auth_api.bootstrap_users()


async def token(client: AsyncClient, user: str, pw: str) -> dict[str, str]:
    r = await client.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_password_hash_is_salted_and_verifies() -> None:
    a, b = security.hash_password("s3cret"), security.hash_password("s3cret")
    assert a != b and a.startswith("scrypt$")
    assert security.verify_password("s3cret", a)
    assert not security.verify_password("wrong", a)
    assert not security.verify_password("s3cret", "md5$garbage")


async def test_roles_are_enforced(auth_on: None, client: AsyncClient) -> None:
    assert (await client.get("/api/incidents")).status_code == 401

    viewer = await token(client, "ada", "pw-viewer")
    assert (await client.get("/api/incidents", headers=viewer)).status_code == 200
    assert (await client.get("/api/auth/me", headers=viewer)).json() == {
        "username": "ada",
        "role": "viewer",
    }
    fake = "00000000-0000-0000-0000-000000000000"
    assert (
        await client.post(
            f"/api/incidents/{fake}/feedback", json={"verdict": "wrong"}, headers=viewer
        )
    ).status_code == 403
    assert (await client.post("/api/ingest/reindex", headers=viewer)).status_code == 403

    responder = await token(client, "bob", "pw-responder")
    # allowed past auth; 404 because the incident doesn't exist
    assert (
        await client.post(
            f"/api/incidents/{fake}/feedback", json={"verdict": "wrong"}, headers=responder
        )
    ).status_code == 404
    assert (await client.post("/api/ingest/reindex", headers=responder)).status_code == 403

    admin = await token(client, "cy", "pw-admin")
    assert (await client.post("/api/ingest/reindex", headers=admin)).status_code == 202


async def test_bad_tokens_rejected(auth_on: None, client: AsyncClient) -> None:
    now = datetime.now(UTC)
    expired = jwt.encode(
        {"sub": "ada", "role": "viewer", "exp": now - timedelta(minutes=1)},
        "test-secret-0123456789abcdef0123456789",
        "HS256",
    )
    forged = jwt.encode(
        {"sub": "ada", "role": "admin", "exp": now + timedelta(hours=1)},
        "other-secret-0123456789abcdef0123456789",
        "HS256",
    )
    # alg=none token built by hand, the way an attacker would
    b64 = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    unsigned = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64({'sub': 'ada', 'role': 'admin'})}."
    for t in (expired, forged, unsigned, "not-a-jwt"):
        r = await client.get("/api/incidents", headers={"Authorization": f"Bearer {t}"})
        assert r.status_code == 401, t


async def test_login_failures_and_rate_limit(auth_on: None, client: AsyncClient) -> None:
    bad_pw = await client.post("/api/auth/login", json={"username": "ada", "password": "nope"})
    no_user = await client.post("/api/auth/login", json={"username": "ghost", "password": "nope"})
    assert bad_pw.status_code == no_user.status_code == 401
    assert bad_pw.json() == no_user.json()  # same message: doesn't reveal which usernames exist
    await client.post("/api/auth/login", json={"username": "ada", "password": "nope"})
    await client.post("/api/auth/login", json={"username": "ada", "password": "nope"})
    blocked = await client.post(
        "/api/auth/login", json={"username": "ada", "password": "pw-viewer"}
    )
    assert blocked.status_code == 429  # even the right password, once over the limit


async def test_machine_key(
    auth_on: None, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyed = SETTINGS.model_copy(update={"ingest_api_key": "k-123"})
    monkeypatch.setattr(deps, "get_settings", lambda: keyed)
    body = {"status": "firing", "receiver": "x", "alerts": []}
    assert (await client.post("/api/webhooks/alertmanager", json=body)).status_code == 401
    assert (
        await client.post("/api/webhooks/alertmanager", json=body, headers={"X-API-Key": "wrong"})
    ).status_code == 401
    assert (
        await client.post("/api/webhooks/alertmanager", json=body, headers={"X-API-Key": "k-123"})
    ).status_code == 202
