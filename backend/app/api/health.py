import asyncio

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.db import engine
from app.redis_client import redis

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Never touches dependencies."""
    return {"status": "ok"}


async def _check_db() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def _check_redis() -> bool:
    try:
        return bool(await redis.ping())
    except Exception:
        return False


@router.get("/readyz")
async def readyz(response: Response) -> dict[str, object]:
    """Readiness: dependencies reachable. Load balancer only routes to ready replicas."""
    db_ok, redis_ok = await asyncio.gather(
        asyncio.wait_for(_check_db(), timeout=2),
        asyncio.wait_for(_check_redis(), timeout=2),
        return_exceptions=True,
    )
    checks = {"postgres": db_ok is True, "redis": redis_ok is True}
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready", "checks": checks}
