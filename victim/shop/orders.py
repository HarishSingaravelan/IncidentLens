"""orders: creates orders (reserve stock, then charge) and serves a cached catalogue."""

import json
import os
import uuid

from pydantic import BaseModel
from redis.asyncio import Redis

from shop.common import CACHE_REQUESTS, Chaos, DBPool, call_upstream, chaos, create_app, log, run

INVENTORY_URL = os.environ.get("INVENTORY_URL", "http://inventory:8000")
PAYMENTS_URL = os.environ.get("PAYMENTS_URL", "http://payments:8000")
CATALOG_KEY = "catalog:v1"
CATALOG_TTL_S = int(os.environ.get("CATALOG_TTL_S", "30"))

redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://shop-redis:6379/0"))
pool = DBPool(size=10, acquire_timeout=2.0)


async def on_chaos_change(c: Chaos) -> None:
    if c.cache_stampede:
        await redis.flushdb()


app = create_app(on_chaos_change=on_chaos_change)


class OrderIn(BaseModel):
    sku: str
    qty: int = 1
    currency: str = "USD"


@app.get("/catalog")
async def catalog() -> list[dict[str, object]]:
    cached = await redis.get(CATALOG_KEY)
    if cached is not None:
        CACHE_REQUESTS.labels("orders", "hit").inc()
        return json.loads(cached)  # type: ignore[no-any-return]

    CACHE_REQUESTS.labels("orders", "miss").inc()
    log.info("cache miss, loading catalog from inventory", key=CATALOG_KEY)
    items = await call_upstream("inventory", "GET", f"{INVENTORY_URL}/items", timeout=3.0)
    # under eviction pressure entries vanish almost immediately
    ttl_ms = 50 if chaos.cache_stampede else CATALOG_TTL_S * 1000
    await redis.set(CATALOG_KEY, json.dumps(items), px=ttl_ms)
    return items  # type: ignore[no-any-return]


@app.post("/orders")
async def create_order(o: OrderIn) -> dict[str, object]:
    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    await pool.query("INSERT INTO orders (id, sku, qty, status) VALUES ($1, $2, $3, 'new')")
    reservation = await call_upstream(
        "inventory", "POST", f"{INVENTORY_URL}/reserve", timeout=3.0, json={"sku": o.sku, "qty": o.qty}
    )
    payment = await call_upstream(
        "payments",
        "POST",
        f"{PAYMENTS_URL}/charge",
        timeout=5.0,
        json={"order_id": order_id, "amount": reservation["price"] * o.qty, "currency": o.currency},
    )
    await pool.query("UPDATE orders SET status = 'paid' WHERE id = $1")
    return {"order_id": order_id, "charge_id": payment["charge_id"]}


if __name__ == "__main__":
    run(app)
