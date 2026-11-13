"""gateway: public edge of the shop. Fans requests out to orders."""

import asyncio
import json
import os

from pydantic import BaseModel

from shop.common import call_upstream, create_app, log, request_id_var, run

ORDERS_URL = os.environ.get("ORDERS_URL", "http://orders:8000")
MEM_LIMIT_MB = int(os.environ.get("MEM_LIMIT_MB", "256"))
# feature flag shipped by a deploy: memoise rendered catalogue per client session
RESPONSE_CACHE = os.environ.get("FEATURE_RESPONSE_CACHE", "false") == "true"
_response_cache: dict[str, bytes] = {}  # bug: keyed per request, never evicted


def _rss_mb() -> float:
    try:
        with open("/proc/self/statm") as f:
            pages = int(f.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024
    except (OSError, ValueError):
        return 0.0


async def _memory_monitor() -> None:
    """Periodic runtime stats, like a JVM/Go runtime would emit."""
    while True:
        await asyncio.sleep(10)
        rss = _rss_mb()
        pct = rss / MEM_LIMIT_MB * 100
        fields = {"rss_mb": round(rss, 1), "limit_mb": MEM_LIMIT_MB, "usage_pct": round(pct, 1)}
        if pct > 70:
            log.warning("memory usage high", **fields)
        else:
            log.debug("runtime stats", **fields)


async def startup() -> None:
    asyncio.get_running_loop().create_task(_memory_monitor())


app = create_app(on_startup=startup)


class CheckoutIn(BaseModel):
    sku: str
    qty: int = 1
    currency: str = "USD"


@app.get("/products")
async def products() -> list[dict[str, object]]:
    items: list[dict[str, object]] = await call_upstream(
        "orders", "GET", f"{ORDERS_URL}/catalog", timeout=5.0
    )
    if RESPONSE_CACHE:
        # rendered page with per-session personalisation padding (~150 KB)
        _response_cache[request_id_var.get()] = json.dumps(items).encode() * 80
    return items


@app.post("/checkout")
async def checkout(c: CheckoutIn) -> dict[str, object]:
    return await call_upstream(  # type: ignore[no-any-return]
        "orders", "POST", f"{ORDERS_URL}/orders", timeout=8.0, json=c.model_dump()
    )


if __name__ == "__main__":
    run(app)
