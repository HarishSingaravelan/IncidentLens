"""inventory: product catalogue and stock reservations. Leaf service (no upstreams)."""

import random

from fastapi import HTTPException
from pydantic import BaseModel

from shop.common import DBPool, create_app, log, run

pool = DBPool(size=5, acquire_timeout=2.0)
app = create_app()

STOCK: dict[str, int] = {f"SKU-{i:04d}": random.randint(50, 500) for i in range(1, 41)}
PRICES: dict[str, float] = {sku: round(random.uniform(5, 250), 2) for sku in STOCK}


class Reservation(BaseModel):
    sku: str
    qty: int = 1


@app.get("/items")
async def list_items() -> list[dict[str, object]]:
    # unindexed scan over the items table: expensive, which is why orders caches it
    await pool.query("SELECT * FROM items JOIN stock USING (sku) ORDER BY sku", ms=(300, 500))
    return [{"sku": s, "price": PRICES[s], "stock": STOCK[s]} for s in STOCK]


@app.post("/reserve")
async def reserve(r: Reservation) -> dict[str, object]:
    if r.sku not in STOCK:
        raise HTTPException(404, f"unknown sku {r.sku}")
    await pool.query("UPDATE stock SET qty = qty - $1 WHERE sku = $2 AND qty >= $1", ms=(5, 20))
    if STOCK[r.sku] < r.qty:
        log.info("insufficient stock, replenishing", sku=r.sku)
        STOCK[r.sku] += 500
    STOCK[r.sku] -= r.qty
    return {"sku": r.sku, "reserved": r.qty, "price": PRICES[r.sku]}


if __name__ == "__main__":
    run(app)
