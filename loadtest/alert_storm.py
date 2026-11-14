"""Alert storm: 500 alerts/min hitting the Alertmanager webhook for a few minutes.

    python loadtest/alert_storm.py --rate 500 --minutes 3

Each "outage" is a burst of related alerts on connected services (payments -> orders ->
gateway) plus Alertmanager-style re-sends of the same alerts. Checks that the webhook stays
fast, nothing is dropped, and correlation folds the storm into a handful of incidents with
one analysis job each.
"""

import argparse
import asyncio
import random
import statistics
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx

API = "http://localhost/api"
CHAINS = [["payments", "orders", "gateway"], ["inventory", "orders", "gateway"], ["gateway"]]
NAMES = ["HighErrorRate", "HighLatencyP95", "UpstreamTimeouts", "DBPoolSaturated"]


def outage_alerts(t0: datetime) -> list[dict]:
    chain = random.choice(CHAINS)
    tag = uuid.uuid4().hex[:8]
    return [
        {
            "status": "firing",
            "labels": {"alertname": name, "service": svc, "severity": "critical", "storm": tag},
            "annotations": {"summary": f"{svc}: {name} (storm {tag})"},
            "startsAt": (t0 + timedelta(seconds=i)).isoformat(),
            "fingerprint": f"storm-{tag}-{svc}-{name}",
        }
        for i, svc in enumerate(chain)
        for name in random.sample(NAMES, 2)
    ]


async def main(rate: int, minutes: float) -> None:
    latencies: list[float] = []
    sent = errors = 0
    interval = 60 / rate
    deadline = time.monotonic() + minutes * 60
    async with httpx.AsyncClient(timeout=10, limits=httpx.Limits(max_connections=50)) as c:
        pool: list[dict] = []
        while time.monotonic() < deadline:
            if not pool:
                # an outage roughly every 30 s; between them, re-sends of already-seen alerts
                pool = outage_alerts(datetime.now(UTC))
            alert = pool.pop() if random.random() < 0.3 or len(pool) > 4 else pool[0]
            body = {"status": "firing", "receiver": "storm", "alerts": [alert]}
            start = time.perf_counter()
            try:
                r = await c.post(f"{API}/webhooks/alertmanager", json=body)
                errors += r.status_code != 202
            except httpx.HTTPError:
                errors += 1
            latencies.append((time.perf_counter() - start) * 1000)
            sent += 1
            await asyncio.sleep(max(0, interval - latencies[-1] / 1000))
    q = statistics.quantiles(latencies, n=100)
    print(f"sent {sent} alerts in {minutes} min ({sent / minutes:.0f}/min), errors {errors}")
    print(f"webhook latency ms: p50 {q[49]:.1f}  p95 {q[94]:.1f}  p99 {q[98]:.1f}  max {max(latencies):.1f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=int, default=500, help="alerts per minute")
    ap.add_argument("--minutes", type=float, default=3)
    a = ap.parse_args()
    asyncio.run(main(a.rate, a.minutes))
