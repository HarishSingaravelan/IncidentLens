"""Analysis progress events: Redis pub/sub for live listeners + a short capped list so a
browser that connects mid-analysis still sees what already happened."""

import json
from datetime import UTC, datetime
from typing import Any

from app.redis_client import redis

HISTORY = 50
TTL_S = 24 * 3600


def channel(incident_id: str) -> str:
    return f"incident:{incident_id}:events"


async def publish(incident_id: str, stage: str, message: str, **data: Any) -> None:
    event = json.dumps(
        {"stage": stage, "message": message, "ts": datetime.now(UTC).isoformat(), **data}
    )
    key = f"{channel(incident_id)}:history"
    async with redis.pipeline(transaction=False) as p:
        p.rpush(key, event)
        p.ltrim(key, -HISTORY, -1)
        p.expire(key, TTL_S)
        p.publish(channel(incident_id), event)
        await p.execute()


async def reset(incident_id: str) -> None:
    """A new analysis run starts a fresh history (a re-analysis must not replay the old 'done')."""
    await redis.delete(f"{channel(incident_id)}:history")


async def history(incident_id: str) -> list[dict[str, Any]]:
    raw: list[str] = await redis.lrange(f"{channel(incident_id)}:history", 0, -1)  # type: ignore[misc]
    return [json.loads(e) for e in raw]
