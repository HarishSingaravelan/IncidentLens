"""Shared plumbing for the demo shop: the "victim" system that IncidentLens watches.

Every service gets: JSON logs, Prometheus metrics, request-id propagation, a simulated
DB connection pool, an upstream HTTP helper and a /chaos control endpoint.

Fault injection is deliberately invisible in the logs: a leaked DB connection produces the
same QueuePool timeout a real leak would, a memory leak ends in a real OOM kill, etc.
The copilot has to diagnose symptoms, never read "chaos enabled" from a log line.
"""

import asyncio
import json
import logging
import os
import random
import sys
import time
import traceback
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel

SERVICE = os.environ.get("SERVICE_NAME", "unknown")
VERSION = os.environ.get("APP_VERSION", "v1.0.0")

# ---------------------------------------------------------------- logging

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "service": SERVICE,
            "version": VERSION,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        payload.update(getattr(record, "fields", {}))
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            payload["error"] = f"{type(exc).__module__}.{type(exc).__qualname__}: {exc}"
            payload["stack"] = "".join(traceback.format_exception(exc))[-3000:]
        return json.dumps(payload)


def _configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class Log:
    """Tiny structured logger: log.info("msg", key=value)."""

    def __init__(self, name: str) -> None:
        self._l = logging.getLogger(name)

    def _log(self, level: int, msg: str, exc_info: bool = False, **fields: Any) -> None:
        self._l.log(level, msg, exc_info=exc_info, extra={"fields": fields})

    def debug(self, msg: str, **f: Any) -> None:
        self._log(logging.DEBUG, msg, **f)

    def info(self, msg: str, **f: Any) -> None:
        self._log(logging.INFO, msg, **f)

    def warning(self, msg: str, **f: Any) -> None:
        self._log(logging.WARNING, msg, **f)

    def error(self, msg: str, exc_info: bool = False, **f: Any) -> None:
        self._log(logging.ERROR, msg, exc_info=exc_info, **f)


log = Log(SERVICE)

# ---------------------------------------------------------------- metrics

REQUESTS = Counter(
    "http_requests", "HTTP requests handled", ["service", "method", "route", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["service", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10),
)
DB_POOL_SIZE = Gauge("db_pool_size", "DB pool max connections", ["service"])
DB_POOL_IN_USE = Gauge("db_pool_in_use", "DB connections checked out", ["service"])
DB_POOL_WAIT = Histogram(
    "db_pool_wait_seconds",
    "Time waiting to acquire a DB connection",
    ["service"],
    buckets=(0.001, 0.01, 0.05, 0.1, 0.5, 1, 2, 5),
)
UPSTREAM_ERRORS = Counter(
    "upstream_errors", "Failed calls to dependencies", ["service", "upstream", "kind"]
)
CACHE_REQUESTS = Counter("cache_requests", "Cache lookups", ["service", "result"])
BUILD_INFO = Gauge("build_info", "Running build", ["service", "version"])
BUILD_INFO.labels(SERVICE, VERSION).set(1)

# ---------------------------------------------------------------- chaos state


class Chaos(BaseModel):
    """Runtime fault switches, set via POST /chaos. All off by default."""

    latency_ms: int = 0  # extra latency on every request
    error_rate: float = 0.0  # fraction of requests failing with an internal error
    memory_leak_mb: float = 0.0  # MB retained per request (never freed)
    db_leak_rate: float = 0.0  # fraction of DB queries that never return their connection
    dependency_timeout: bool = False  # external dependency stops responding
    cache_stampede: bool = False  # cache entries evicted immediately


chaos = Chaos()
_leaked: list[bytes] = []


class ServiceError(Exception):
    """An error that maps to an HTTP status (e.g. upstream failures -> 502/504)."""

    status_code = 500


class UpstreamError(ServiceError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class QueuePoolTimeout(ServiceError):
    """Mirrors sqlalchemy.exc.TimeoutError raised when the pool is exhausted."""


# log it under the name a real SQLAlchemy app would show
QueuePoolTimeout.__module__ = "sqlalchemy.exc"
QueuePoolTimeout.__qualname__ = "TimeoutError"


# ---------------------------------------------------------------- simulated DB pool


_pools: list["DBPool"] = []


class DBPool:
    """A connection pool with realistic exhaustion behaviour, minus a real database.

    Queries hold a connection for a random duration. With chaos.db_leak_rate > 0 some
    queries never release their connection (like a forgotten transaction), so the pool
    drains and callers start timing out exactly as they would with SQLAlchemy.
    """

    def __init__(self, size: int = 10, acquire_timeout: float = 2.0) -> None:
        self.size = size
        self.acquire_timeout = acquire_timeout
        self._sem = asyncio.Semaphore(size)
        self._in_use = 0
        self._leaks: set[asyncio.Task[None]] = set()
        _pools.append(self)
        DB_POOL_SIZE.labels(SERVICE).set(size)
        DB_POOL_IN_USE.labels(SERVICE).set(0)

    async def _acquire(self) -> None:
        start = time.perf_counter()
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self.acquire_timeout)
        except TimeoutError:
            DB_POOL_WAIT.labels(SERVICE).observe(time.perf_counter() - start)
            raise QueuePoolTimeout(
                f"QueuePool limit of size {self.size} overflow 0 reached, "
                f"connection timed out, timeout {self.acquire_timeout:.2f}"
            ) from None
        DB_POOL_WAIT.labels(SERVICE).observe(time.perf_counter() - start)
        self._in_use += 1
        DB_POOL_IN_USE.labels(SERVICE).set(self._in_use)

    def _release(self) -> None:
        self._in_use -= 1
        DB_POOL_IN_USE.labels(SERVICE).set(self._in_use)
        self._sem.release()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[None]:
        await self._acquire()
        try:
            yield
        finally:
            self._release()

    async def query(self, sql: str, ms: tuple[float, float] = (3, 15)) -> None:
        if chaos.db_leak_rate and random.random() < chaos.db_leak_rate:
            await self._acquire()
            task = asyncio.get_running_loop().create_task(self._hold_leaked(sql))
            self._leaks.add(task)
            task.add_done_callback(self._leaks.discard)
            await asyncio.sleep(random.uniform(*ms) / 1000)
            return
        async with self.connection():
            await asyncio.sleep(random.uniform(*ms) / 1000)

    async def _hold_leaked(self, sql: str) -> None:
        """A transaction that never commits: holds the connection for minutes."""
        try:
            await asyncio.sleep(15)
            log.warning(
                "slow query still running",
                duration_ms=15000,
                sql=sql,
                pool_in_use=self._in_use,
                pool_size=self.size,
            )
            await asyncio.sleep(285)
        finally:
            self._release()

    def release_leaked(self) -> None:
        """What a restart would do: kill the stuck transactions."""
        for task in list(self._leaks):
            task.cancel()


# ---------------------------------------------------------------- upstream calls

_client: httpx.AsyncClient | None = None


async def call_upstream(
    upstream: str, method: str, url: str, timeout: float, **kwargs: Any
) -> Any:
    assert _client is not None
    try:
        r = await _client.request(
            method,
            url,
            timeout=timeout,
            headers={"x-request-id": request_id_var.get()},
            **kwargs,
        )
    except httpx.ConnectTimeout as e:
        UPSTREAM_ERRORS.labels(SERVICE, upstream, "connect").inc()
        raise UpstreamError(502, f"cannot connect to upstream {upstream} at {url}: connect timeout") from e
    except httpx.TimeoutException:
        UPSTREAM_ERRORS.labels(SERVICE, upstream, "timeout").inc()
        raise UpstreamError(
            504, f"upstream {upstream} timed out after {timeout:.1f}s ({method} {url})"
        ) from None
    except httpx.ConnectError as e:
        UPSTREAM_ERRORS.labels(SERVICE, upstream, "connect").inc()
        raise UpstreamError(502, f"cannot connect to upstream {upstream} at {url}: {e}") from e
    if r.status_code >= 500:
        UPSTREAM_ERRORS.labels(SERVICE, upstream, "http_5xx").inc()
        raise UpstreamError(502, f"upstream {upstream} returned {r.status_code} for {method} {url}")
    if r.status_code >= 400:
        raise UpstreamError(r.status_code, f"upstream {upstream} rejected request: {r.text[:200]}")
    return r.json()


# ---------------------------------------------------------------- app factory

SILENT_PATHS = {"/metrics", "/healthz", "/chaos"}
SUCCESS_LOG_SAMPLE = float(os.environ.get("SUCCESS_LOG_SAMPLE", "0.1"))

StartupHook = Callable[[], Awaitable[None]]
ChaosHook = Callable[[Chaos], Awaitable[None]]


def create_app(
    on_startup: StartupHook | None = None, on_chaos_change: ChaosHook | None = None
) -> FastAPI:
    _configure_logging()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        global _client
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=200))
        if on_startup:
            await on_startup()
        log.info("service started", version=VERSION)
        yield
        await _client.aclose()
        log.info("service stopping")

    app = FastAPI(title=SERVICE, lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if path in SILENT_PATHS:
            return await call_next(request)

        request_id_var.set(request.headers.get("x-request-id") or uuid.uuid4().hex[:16])
        start = time.perf_counter()
        try:
            if chaos.latency_ms:
                await asyncio.sleep(chaos.latency_ms / 1000 * random.uniform(0.8, 1.2))
            if chaos.memory_leak_mb:
                _leaked.append(b"\x01" * int(chaos.memory_leak_mb * 1024 * 1024))
            if chaos.error_rate and random.random() < chaos.error_rate:
                raise RuntimeError("unexpected None while serialising response body")
            response = await call_next(request)
        except ServiceError as e:
            log.error(str(e), exc_info=True, method=request.method, path=path)
            response = JSONResponse({"error": str(e)}, status_code=e.status_code)
        except Exception:
            log.error("unhandled exception", exc_info=True, method=request.method, path=path)
            response = JSONResponse({"error": "internal server error"}, status_code=500)

        elapsed = time.perf_counter() - start
        route_obj = request.scope.get("route")
        route = getattr(route_obj, "path", "unmatched")
        status = response.status_code
        REQUESTS.labels(SERVICE, request.method, route, str(status)).inc()
        LATENCY.labels(SERVICE, route).observe(elapsed)

        fields = {
            "method": request.method,
            "route": route,
            "status": status,
            "duration_ms": round(elapsed * 1000, 1),
        }
        if status >= 500:
            log.error("request failed", **fields)
        elif elapsed > 1.0:
            log.warning("slow request", **fields)
        elif random.random() < SUCCESS_LOG_SAMPLE:
            log.info("request completed", **fields)
        return response

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": VERSION}

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/chaos")
    async def get_chaos() -> Chaos:
        return chaos

    @app.post("/chaos")
    async def set_chaos(patch: dict[str, Any]) -> Chaos:
        for key, value in patch.items():
            if key not in Chaos.model_fields:
                return JSONResponse({"error": f"unknown fault {key!r}"}, status_code=400)  # type: ignore[return-value]
            setattr(chaos, key, type(getattr(chaos, key))(value))
        if on_chaos_change:
            await on_chaos_change(chaos)
        return chaos

    @app.delete("/chaos")
    async def reset_chaos() -> Chaos:
        for key, field in Chaos.model_fields.items():
            setattr(chaos, key, field.default)
        _leaked.clear()
        for pool in _pools:
            pool.release_leaked()
        if on_chaos_change:
            await on_chaos_change(chaos)
        return chaos

    return app


def run(app: FastAPI) -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000, log_config=None, access_log=False)
