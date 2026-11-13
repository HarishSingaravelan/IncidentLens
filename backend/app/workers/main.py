"""arq worker entrypoint: background jobs (ingestion now, incident analysis in Phase 5)."""

from pathlib import Path
from typing import Any, ClassVar

import httpx
from arq.connections import RedisSettings
from prometheus_client import start_http_server

from app.analysis.analyzer import analyze_incident as run_analysis
from app.config import get_settings
from app.ingest.embedder import get_embedder
from app.ingest.pipeline import ingest_paths
from app.logging import configure_logging

WORKER_METRICS_PORT = 9100


async def ping(_: dict[str, Any]) -> str:
    """Smoke-test task: proves api -> redis -> worker round trip works."""
    return "pong"


async def ingest(_: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    report = await ingest_paths([Path(p) for p in paths])
    return report.__dict__


async def analyze_incident(
    ctx: dict[str, Any], incident_id: str, use_cache: bool = True
) -> dict[str, Any]:
    return await run_analysis(incident_id, ctx["http"], use_cache=use_cache)


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(get_settings().log_level)
    start_http_server(WORKER_METRICS_PORT)  # Prometheus scrapes the worker here
    get_embedder()  # load the model once at boot, not on the first job
    ctx["http"] = httpx.AsyncClient(timeout=20, limits=httpx.Limits(max_connections=50))


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["http"].aclose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping, ingest, analyze_incident]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4  # embedding is CPU-bound; more concurrency only adds contention
    job_timeout = 900
    keep_result = 3600
    health_check_interval = 10
