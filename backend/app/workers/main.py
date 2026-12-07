"""arq worker entrypoint: background jobs (ingestion, incident analysis, remediation)."""

from pathlib import Path
from typing import Any, ClassVar

import httpx
import structlog
from arq.connections import RedisSettings
from prometheus_client import start_http_server

from app.analysis.analyzer import analyze_incident as run_analysis
from app.config import get_settings
from app.ingest.embedder import get_embedder
from app.ingest.pipeline import ingest_paths
from app.llm.gateway import LLMGateway, build_providers
from app.logging import configure_logging
from app.remediation import runner as remediation
from app.remediation.graph import build_graph
from app.remediation.remote import AgentCoreGraph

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


async def remediate(ctx: dict[str, Any], remediation_id: str) -> str:
    """Propose + check a fix, then pause for human approval (LangGraph interrupt)."""
    return await remediation.start(ctx["remediation_graph"], remediation_id)


async def resume_remediation(
    ctx: dict[str, Any], remediation_id: str, action: str, comment: str | None = None
) -> str:
    """Continue a paused remediation with the reviewer's decision."""
    return await remediation.resume(ctx["remediation_graph"], remediation_id, action, comment)


async def startup(ctx: dict[str, Any]) -> None:
    s = get_settings()
    configure_logging(s.log_level)
    start_http_server(WORKER_METRICS_PORT)  # Prometheus scrapes the worker here
    get_embedder()  # load the model once at boot, not on the first job
    ctx["http"] = httpx.AsyncClient(timeout=20, limits=httpx.Limits(max_connections=50))
    saver, ctx["checkpoint_pool"] = await remediation.open_checkpointer()
    if s.agent_runtime == "agentcore" and not s.agentcore_runtime_arn:
        structlog.get_logger().warning(
            "agentcore_runtime_arn_missing", detail="running fixes locally; deploy infra/agentcore"
        )
    if s.agent_runtime == "agentcore" and s.agentcore_runtime_arn:
        # the fix agent runs on Bedrock AgentCore; state lives in AgentCore Memory
        ctx["remediation_graph"] = AgentCoreGraph(s.agentcore_runtime_arn, remediation.db_update)
    else:
        fix_settings = s.model_copy(update=s.remediation_overrides())
        gateway = LLMGateway(build_providers(fix_settings, ctx["http"]), fix_settings)
        ctx["remediation_graph"] = build_graph(gateway, remediation.db_update, saver)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["http"].aclose()
    await ctx["checkpoint_pool"].close()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ping,
        ingest,
        analyze_incident,
        remediate,
        resume_remediation,
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4  # embedding is CPU-bound; more concurrency only adds contention
    job_timeout = 900
    keep_result = 3600
    health_check_interval = 10
