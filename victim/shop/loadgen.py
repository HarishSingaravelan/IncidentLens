"""Background shoppers: steady traffic so metrics and logs look like a live system."""

import asyncio
import os
import random
import time
from collections import Counter

import httpx

GATEWAY = os.environ.get("GATEWAY_URL", "http://gateway:8000")
RPS = float(os.environ.get("LOADGEN_RPS", "15"))
CHECKOUT_RATIO = float(os.environ.get("LOADGEN_CHECKOUT_RATIO", "0.25"))
CURRENCIES = (["USD"] * 50) + (["EUR"] * 25) + (["GBP"] * 15) + (["INR"] * 10)

stats: Counter[str] = Counter()


async def one_request(client: httpx.AsyncClient) -> None:
    try:
        if random.random() < CHECKOUT_RATIO:
            body = {
                "sku": f"SKU-{random.randint(1, 40):04d}",
                "qty": random.randint(1, 3),
                "currency": random.choice(CURRENCIES),
            }
            r = await client.post(f"{GATEWAY}/checkout", json=body, timeout=15)
        else:
            r = await client.get(f"{GATEWAY}/products", timeout=15)
        stats[str(r.status_code)] += 1
    except httpx.HTTPError as e:
        stats[type(e).__name__] += 1


async def main() -> None:
    interval = 1 / RPS
    last_report = time.monotonic()
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=100)) as client:
        while True:
            asyncio.get_running_loop().create_task(one_request(client))
            await asyncio.sleep(random.expovariate(1 / interval))  # Poisson arrivals
            if time.monotonic() - last_report > 30:
                print(f"loadgen last 30s: {dict(stats)}", flush=True)
                stats.clear()
                last_report = time.monotonic()


if __name__ == "__main__":
    asyncio.run(main())
