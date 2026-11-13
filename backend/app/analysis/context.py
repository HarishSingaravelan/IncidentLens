"""Gather everything the copilot needs about an incident, as citable evidence.

Collectors run concurrently, each with its own timeout. A failing collector (Loki down,
Prometheus slow) is recorded and skipped: the analysis continues with partial context
instead of failing.

All collectors take an explicit reference time instead of "now", so replaying a past
incident (Phase 7) sees exactly what a live analysis would have seen.
"""

import asyncio
import time
from collections.abc import Coroutine
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Alert, Deploy
from app.retrieval.engine import retrieve
from app.retrieval.query_builder import AlertContext, build_query
from app.retrieval.signatures import Signature, mine_signatures
from app.retrieval.temporal import score_deploys
from app.retrieval.topology import Topology, get_topology
from app.retrieval.types import Filters, RetrievalConfig

log = structlog.get_logger()

LOOKBACK_BEFORE_ALERT = timedelta(minutes=10)
COLLECTOR_TIMEOUT_S = 15.0


@dataclass
class Evidence:
    id: str  # A1, L1, M1, D1, K1 ...
    kind: str  # alert | log | metric | deploy | knowledge
    text: str  # compact line shown to the LLM and in the UI
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class IncidentContext:
    incident_id: str
    services: list[str]
    started_at: datetime
    at: datetime
    alerts: list[Evidence] = field(default_factory=list)
    logs: list[Evidence] = field(default_factory=list)
    metrics: list[Evidence] = field(default_factory=list)
    deploys: list[Evidence] = field(default_factory=list)
    knowledge: list[Evidence] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    retrieval_query: str = ""
    primary_service: str | None = None
    errors: dict[str, str] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)

    @property
    def evidence(self) -> list[Evidence]:
        return self.alerts + self.logs + self.metrics + self.deploys + self.knowledge

    def by_id(self) -> dict[str, Evidence]:
        return {e.id: e for e in self.evidence}


# ---------------------------------------------------------------- alerts


def alert_evidence(alerts: "list[AlertRow]") -> list[Evidence]:
    out = []
    for i, a in enumerate(sorted(alerts, key=lambda a: a.starts_at), 1):
        summary = a.annotations.get("summary", "")
        extra = {k: v for k, v in a.labels.items() if k in ("upstream",)}
        out.append(
            Evidence(
                f"A{i}",
                "alert",
                f"{a.alertname} on {a.service} ({a.severity}) since {a.starts_at:%H:%M:%S} UTC"
                f"{' ' + str(extra) if extra else ''}: {summary}",
                {
                    "alertname": a.alertname,
                    "service": a.service,
                    "starts_at": a.starts_at.isoformat(),
                },
            )
        )
    return out


# ---------------------------------------------------------------- logs (Loki)


async def collect_logs(
    client: httpx.AsyncClient, services: list[str], start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """Aggregate in Loki, not in Python: count error/warning lines grouped by
    (service, level, msg, error) over the window. Exact counts, tiny response, no paging."""
    rng = max(int((end - start).total_seconds()), 60)
    service_re = "|".join(services)
    selector = '{env="demo", service=~"' + service_re + '", level=~"error|warning"}'
    query = (
        f"sum by (service, level, msg, error) (count_over_time({selector} "
        f'| json msg="msg", error="error" | __error__="" [{rng}s]))'
    )
    s = get_settings()
    r = await client.get(
        f"{s.loki_url}/loki/api/v1/query", params={"query": query, "time": end.timestamp()}
    )
    r.raise_for_status()
    records = []
    for series in r.json()["data"]["result"]:
        m = series["metric"]
        records.append(
            {
                "service": m.get("service", "?"),
                "level": m.get("level", "?"),
                "msg": m.get("msg", ""),
                "error": m.get("error") or None,
                "_count": int(float(series["value"][1])),
            }
        )
    return records


def log_evidence(sigs: list[Signature]) -> list[Evidence]:
    """Origin errors first, relayed ("upstream X returned 500") after and labelled as such,
    generic lines ("request failed") dropped: they carry no information."""
    informative = [s for s in sigs if not s.is_generic]
    ordered = sorted(informative, key=lambda s: (s.is_passthrough, -s.count))
    return [
        Evidence(
            f"L{i}",
            "log",
            f"{s.service} {s.level} x{s.count}: {s.sample or s.template}"
            + (f" [{s.error_type}]" if s.error_type else "")
            + (" (relayed error from a dependency)" if s.is_passthrough else ""),
            {
                "service": s.service,
                "count": s.count,
                "template": s.template,
                "error_type": s.error_type,
                "relayed": s.is_passthrough,
            },
        )
        for i, s in enumerate(ordered, 1)
    ]


# ---------------------------------------------------------------- metrics (Prometheus)

METRIC_QUERIES: list[tuple[str, str, str]] = [
    # (name, promql, format)
    (
        "5xx error ratio",
        'sum by (service) (rate(http_requests_total{status=~"5.."}[1m])) '
        "/ sum by (service) (rate(http_requests_total[1m]))",
        "pct",
    ),
    (
        "p95 latency",
        "histogram_quantile(0.95, sum by (service, le) "
        "(rate(http_request_duration_seconds_bucket[1m])))",
        "s",
    ),
    ("request rate now", "sum by (service) (rate(http_requests_total[1m]))", "rps"),
    (
        "request rate 15m earlier",
        "sum by (service) (rate(http_requests_total[1m] offset 15m))",
        "rps",
    ),
    ("DB pool in use", "max by (service) (db_pool_in_use / db_pool_size)", "pct"),
    (
        "upstream errors",
        "sum by (service, upstream, kind) (rate(upstream_errors_total[1m])) > 0",
        "rps",
    ),
    (
        "cache hit ratio",
        'sum by (service) (rate(cache_requests_total{result="hit"}[1m])) '
        "/ sum by (service) (rate(cache_requests_total[1m]))",
        "pct",
    ),
    ("resident memory", "max by (service) (process_resident_memory_bytes)", "mib"),
    (
        "process restarts (10m)",
        "max by (service) (changes(process_start_time_seconds[10m])) > 0",
        "n",
    ),
]


def _fmt(v: float, kind: str) -> str:
    if kind == "pct":
        return f"{v * 100:.0f}%"
    if kind == "s":
        return f"{v:.2f}s"
    if kind == "rps":
        return f"{v:.2f}/s"
    if kind == "mib":
        return f"{v / 2**20:.0f}MiB"
    return f"{v:g}"


async def collect_metrics(client: httpx.AsyncClient, at: datetime) -> list[Evidence]:
    s = get_settings()

    async def one(name: str, promql: str, kind: str) -> tuple[str, str, list[Any]]:
        r = await client.get(
            f"{s.prometheus_url}/api/v1/query", params={"query": promql, "time": at.timestamp()}
        )
        r.raise_for_status()
        return name, kind, r.json()["data"]["result"]

    results = await asyncio.gather(*(one(*q) for q in METRIC_QUERIES))
    out: list[Evidence] = []
    for name, kind, series in results:
        parts = []
        for sr in sorted(series, key=lambda x: str(x["metric"])):
            value = float(sr["value"][1])
            if value != value:  # NaN (0/0, e.g. no traffic)
                continue
            m = sr["metric"]
            label = m.get("service", "?")
            if "upstream" in m:
                label += f"->{m['upstream']}({m.get('kind', '')})"
            parts.append(f"{label}={_fmt(value, kind)}")
        if parts:
            out.append(
                Evidence(
                    f"M{len(out) + 1}", "metric", f"{name}: " + ", ".join(parts), {"metric": name}
                )
            )
    return out


# ---------------------------------------------------------------- raw inputs (replayable)


@dataclass
class AlertRow:
    """Plain alert record: built from the DB live, or from a snapshot on replay."""

    alertname: str
    service: str | None
    severity: str | None
    labels: dict[str, Any]
    annotations: dict[str, Any]
    starts_at: datetime

    @classmethod
    def from_model(cls, a: Alert) -> "AlertRow":
        return cls(a.alertname, a.service, a.severity, a.labels, a.annotations, a.starts_at)


@dataclass
class DeployRow:
    service: str
    git_sha: str
    author: str
    message: str
    diff_summary: str | None
    deployed_at: datetime


@dataclass
class RawInputs:
    """Everything collected live for one analysis, before any modelling choice is applied.

    Stored with each analysis as a *snapshot*: replaying it with a different retrieval
    config, prompt or model changes only the thing under test (Phase 7/8 experiments).
    """

    incident_id: str
    services: list[str]
    started_at: datetime
    at: datetime
    alerts: list[AlertRow]
    log_records: list[dict[str, Any]] = field(default_factory=list)
    metrics: list[Evidence] = field(default_factory=list)
    deploys: list[DeployRow] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        def iso(d: datetime) -> str:
            return d.isoformat()

        return {
            "version": 1,
            "incident_id": self.incident_id,
            "services": self.services,
            "started_at": iso(self.started_at),
            "at": iso(self.at),
            "alerts": [{**asdict(a), "starts_at": iso(a.starts_at)} for a in self.alerts],
            "log_records": self.log_records,
            "metrics": [asdict(m) for m in self.metrics],
            "deploys": [{**asdict(d), "deployed_at": iso(d.deployed_at)} for d in self.deploys],
            "errors": self.errors,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "RawInputs":
        ts = datetime.fromisoformat
        return cls(
            incident_id=d["incident_id"],
            services=d["services"],
            started_at=ts(d["started_at"]),
            at=ts(d["at"]),
            alerts=[AlertRow(**{**a, "starts_at": ts(a["starts_at"])}) for a in d["alerts"]],
            log_records=d["log_records"],
            metrics=[Evidence(**m) for m in d["metrics"]],
            deploys=[DeployRow(**{**x, "deployed_at": ts(x["deployed_at"])}) for x in d["deploys"]],
            errors=d.get("errors", {}),
        )


# ---------------------------------------------------------------- deploys


async def fetch_deploys(started_at: datetime) -> list[DeployRow]:
    async with SessionLocal() as session:
        rows = (
            await session.scalars(
                select(Deploy).where(
                    Deploy.deployed_at >= started_at - timedelta(hours=24),
                    Deploy.deployed_at <= started_at + timedelta(minutes=1),
                )
            )
        ).all()
    return [
        DeployRow(d.service, d.git_sha, d.author, d.message, d.diff_summary, d.deployed_at)
        for d in rows
    ]


def deploy_evidence(
    deploys: list[DeployRow], started_at: datetime, primary_service: str
) -> list[Evidence]:
    ranked = score_deploys(deploys, started_at, primary_service, get_topology())
    out = []
    for i, sd in enumerate([r for r in ranked if r.score >= 0.05][:5], 1):
        d = sd.deploy
        out.append(
            Evidence(
                f"D{i}",
                "deploy",
                f"{d.service} deployed {sd.minutes_before_alert:g} min before the first alert "
                f"(sha {d.git_sha[:7]}, by {d.author}, "
                f"relation to {primary_service}: {sd.relation}): "
                f"{d.message}. Diff: {d.diff_summary or 'n/a'}",
                {
                    "service": d.service,
                    "git_sha": d.git_sha,
                    "score": sd.score,
                    "relation": sd.relation,
                },
            )
        )
    return out


# ---------------------------------------------------------------- knowledge


def default_retrieval_config() -> RetrievalConfig:
    return RetrievalConfig(k=6, rerank=get_settings().analysis_rerank)


async def collect_knowledge(
    primary: AlertRow,
    signatures: list[Signature],
    started_at: datetime,
    cfg: RetrievalConfig | None = None,
) -> tuple[str, list[Evidence]]:
    alert = AlertContext(
        alertname=primary.alertname,
        service=primary.service,
        summary=primary.annotations.get("summary"),
        description=primary.annotations.get("description"),
        labels=primary.labels,
    )
    query = build_query(alert, signatures)
    async with SessionLocal() as session:
        res = await retrieve(
            session, query, cfg or default_retrieval_config(), Filters(as_of=started_at)
        )
    out = [
        Evidence(
            f"K{i}",
            "knowledge",
            f"[{h.source_type}: {h.title}] {h.text}",
            {
                "uri": h.uri,
                "title": h.title,
                "source_type": h.source_type,
                "chunk_id": str(h.chunk_id),
            },
        )
        for i, h in enumerate(res.hits, 1)
    ]
    return query, out


# ---------------------------------------------------------------- orchestration


def choose_primary(alerts: list[AlertRow], topo: Topology) -> AlertRow:
    """The alert that best represents the ORIGIN: the deepest failing service (the one the
    other alerting services depend on), then cause-pointing alerts before generic symptoms,
    then critical before warning, then earliest.

    Not simply the first alert: a transient symptom on a caller can fire first (e.g. a
    restart during an unrelated deploy) and would steer retrieval and deploy scoring wrong.
    """
    services = {a.service for a in alerts if a.service}

    def depth(a: AlertRow) -> int:
        if not a.service:
            return 0
        return sum(1 for s in services if s != a.service and topo.depends_on(s, a.service))

    return min(
        alerts,
        key=lambda a: (
            -depth(a),
            a.alertname in SYMPTOM_ALERTS,  # cause-pointing alerts describe the origin better
            0 if a.severity == "critical" else 1,
            a.starts_at,
        ),
    )


# fire for almost any failure and say little about WHY (unlike DBPoolSaturated, UpstreamTimeouts)
SYMPTOM_ALERTS = {"HighErrorRate", "HighLatencyP95"}


async def _timed[R](
    name: str, coro: Coroutine[Any, Any, R], errors: dict[str, str], timings: dict[str, float]
) -> R | None:
    start = time.perf_counter()
    try:
        return await asyncio.wait_for(coro, COLLECTOR_TIMEOUT_S)
    except Exception as e:  # degrade, don't fail
        errors[name] = f"{type(e).__name__}: {e}"[:300]
        log.warning("collector_failed", collector=name, error=errors[name])
        return None
    finally:
        timings[name] = round((time.perf_counter() - start) * 1000, 1)


async def collect_raw(
    incident_id: str,
    alerts: list[AlertRow],
    services: list[str],
    started_at: datetime,
    at: datetime,
    client: httpx.AsyncClient,
) -> RawInputs:
    """Live collection only: logs, metrics, deploys. No modelling choices here."""
    topo = get_topology()
    raw = RawInputs(incident_id, services, started_at, at, alerts)
    log_services = sorted(
        {s for svc in services for s in {svc, *topo.upstreams(svc)}} - topo.external
    )
    since = started_at - LOOKBACK_BEFORE_ALERT
    records, metrics, deploys = await asyncio.gather(
        _timed("logs", collect_logs(client, log_services, since, at), raw.errors, raw.timings_ms),
        _timed("metrics", collect_metrics(client, at), raw.errors, raw.timings_ms),
        _timed("deploys", fetch_deploys(started_at), raw.errors, raw.timings_ms),
    )
    raw.log_records = records or []
    raw.metrics = metrics or []
    raw.deploys = deploys or []
    return raw


async def assemble_context(
    raw: RawInputs, retrieval: RetrievalConfig | None = None
) -> IncidentContext:
    """Turn raw inputs into citable evidence and retrieve knowledge. Deterministic given
    the raw inputs and the knowledge base: this is what replays re-run."""
    topo = get_topology()
    ctx = IncidentContext(raw.incident_id, raw.services, raw.started_at, raw.at)
    ctx.errors = dict(raw.errors)
    ctx.timings_ms = dict(raw.timings_ms)
    ctx.alerts = alert_evidence(raw.alerts)
    primary = choose_primary(raw.alerts, topo)
    ctx.primary_service = primary.service
    ctx.signatures = mine_signatures(raw.log_records, top=8)
    ctx.logs = log_evidence(ctx.signatures)
    ctx.metrics = raw.metrics
    ctx.deploys = deploy_evidence(raw.deploys, raw.started_at, primary.service or "")
    knowledge = await _timed(
        "knowledge",
        collect_knowledge(primary, ctx.signatures, raw.started_at, retrieval),
        ctx.errors,
        ctx.timings_ms,
    )
    if knowledge:
        ctx.retrieval_query, ctx.knowledge = knowledge
    return ctx
