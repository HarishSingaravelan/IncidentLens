"""gateway: public edge of the shop. Fans requests out to orders."""

import asyncio
import os

from pydantic import BaseModel

from shop.common import call_upstream, create_app, log, run

ORDERS_URL = os.environ.get("ORDERS_URL", "http://orders:8000")
MEM_LIMIT_MB = int(os.environ.get("MEM_LIMIT_MB", "256"))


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
    return await call_upstream("orders", "GET", f"{ORDERS_URL}/catalog", timeout=5.0)  # type: ignore[no-any-return]


@app.post("/checkout")
async def checkout(c: CheckoutIn) -> dict[str, object]:
    return await call_upstream(  # type: ignore[no-any-return]
        "orders", "POST", f"{ORDERS_URL}/orders", timeout=8.0, json=c.model_dump()
    )


if __name__ == "__main__":
    run(app)
