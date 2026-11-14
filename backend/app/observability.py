"""HTTP metrics for the API + queue depth, exposed on /api/metrics for Prometheus."""

import contextlib
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import Counter, Gauge, Histogram

from app.redis_client import redis

HTTP_REQUESTS = Counter("api_http_requests", "API requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "api_http_request_seconds",
    "API request latency",
    ["route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
QUEUE_DEPTH = Gauge("arq_queue_depth", "Jobs waiting in the arq queue")
SKIP = {"/api/metrics", "/api/healthz", "/api/readyz"}


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def metrics(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path in SKIP:
            return await call_next(request)
        start = time.perf_counter()
        response = await call_next(request)
        # route template, never the raw path: raw ids would explode metric cardinality
        route = getattr(request.scope.get("route"), "path", "unmatched")
        HTTP_REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        if not route.endswith("/events"):  # SSE streams are long-lived by design
            HTTP_LATENCY.labels(route).observe(time.perf_counter() - start)
        return response


async def refresh_queue_depth() -> None:
    with contextlib.suppress(Exception):  # metrics must never fail the scrape
        QUEUE_DEPTH.set(await redis.zcard("arq:queue"))
