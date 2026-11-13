"""Root-cause analysis: context -> prompt -> LLM (structured) -> validated hypotheses.

If every LLM provider fails, the incident is still useful: it is stored as `degraded` with
the collected evidence and rule-based suspects (top origin error, correlated deploy).
"""

import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from app.analysis import cache as semcache
from app.analysis import events
from app.analysis.context import AlertRow, IncidentContext, assemble_context, collect_raw
from app.analysis.prompt import PROMPT_VERSION, SYSTEM, build_prompt
from app.analysis.schema import AnalysisOut, HypothesisOut, to_label
from app.db import SessionLocal
from app.llm.gateway import LLMGateway, get_gateway
from app.llm.types import AllProvidersFailed, LLMRequest, LLMResponse
from app.models import Hypothesis, Incident
from app.retrieval.topology import get_topology

log = structlog.get_logger()


def validate_citations(
    out: AnalysisOut, ctx: IncidentContext
) -> tuple[list[HypothesisOut], dict[str, Any]]:
    """Keep only evidence ids that exist; penalise hypotheses left without support."""
    known = set(ctx.by_id())
    cited = invalid = 0
    uncited: list[int] = []
    hyps: list[HypothesisOut] = []
    seen: set[tuple[str, str, str]] = set()
    for h in out.hypotheses:
        key = (h.origin_service, h.category, h.cause.strip().lower())
        if key in seen:  # small models sometimes repeat a hypothesis verbatim
            continue
        seen.add(key)
        unique = list(dict.fromkeys(h.evidence_ids))  # a repeated id is not a bad citation
        valid = [i for i in unique if i in known]
        cited += len(unique)
        invalid += len(unique) - len(valid)
        h = h.model_copy(update={"evidence_ids": valid})
        if not valid:
            h = h.model_copy(update={"confidence": round(h.confidence * 0.5, 3)})
            uncited.append(len(hyps))
        hyps.append(h)
    hyps.sort(key=lambda h: h.confidence, reverse=True)
    stats = {
        "citations": cited,
        "invalid_citations": invalid,
        "citation_validity": round((cited - invalid) / cited, 3) if cited else None,
        "uncited_hypotheses": len(uncited),
    }
    return hyps, stats


def fallback_hypotheses(ctx: IncidentContext) -> list[HypothesisOut]:
    """No LLM: surface the strongest raw signals so the responder isn't left empty-handed."""
    out: list[HypothesisOut] = []
    origin = [e for e in ctx.logs if not e.meta.get("relayed")]
    if origin:
        e = origin[0]
        out.append(
            HypothesisOut(
                cause=f"Most frequent origin error: {e.text[:200]}",
                category="other",
                origin_service=e.meta.get("service", "unknown")
                if e.meta.get("service") in {"gateway", "orders", "payments", "inventory"}
                else "unknown",
                confidence=0.3,
                evidence_ids=[e.id],
                reasoning="Rule-based suspect (LLM unavailable): highest-volume non-relayed error.",
                next_steps=[
                    "Read the matching runbook below",
                    "Check the service's recent changes",
                ],
            )
        )
    if ctx.deploys and ctx.deploys[0].meta.get("score", 0) >= 0.3:
        d = ctx.deploys[0]
        out.append(
            HypothesisOut(
                cause=f"Recent deploy may be related: {d.text[:200]}",
                category="other",
                origin_service="unknown",
                confidence=0.2,
                evidence_ids=[d.id],
                reasoning="Rule-based suspect (LLM unavailable): deploy shortly before the alerts "
                "on a related service.",
                next_steps=[
                    "Compare the deploy diff with the error signature",
                    "Consider rollback",
                ],
            )
        )
    return out


def _evidence_json(ctx: IncidentContext) -> list[dict[str, Any]]:
    return [asdict(e) for e in ctx.evidence]


@dataclass
class Diagnosis:
    hypotheses: list[HypothesisOut]
    summary: str
    insufficient: bool
    status: str  # ready | degraded
    citation_stats: dict[str, Any]
    llm: LLMResponse | None
    llm_error: str | None


async def diagnose(
    ctx: IncidentContext, gateway: LLMGateway, incident_id: uuid.UUID | None = None
) -> Diagnosis:
    """The modelling step: evidence -> prompt -> LLM -> validated hypotheses. Pure with
    respect to its inputs, so live analysis and offline eval replays share it exactly."""
    req = LLMRequest(
        system=SYSTEM,
        prompt=build_prompt(ctx, get_topology()),
        purpose="analysis",
        max_tokens=1500,
        incident_id=incident_id,
    )
    try:
        out, llm = await gateway.complete_json(req, AnalysisOut)
    except (AllProvidersFailed, ValidationError, ValueError) as e:
        return Diagnosis(
            hypotheses=fallback_hypotheses(ctx),
            summary="LLM unavailable: showing the collected evidence and rule-based suspects.",
            insufficient=False,
            status="degraded",
            citation_stats={},
            llm=None,
            llm_error=f"{type(e).__name__}: {e}"[:500],
        )
    hyps, stats = validate_citations(out, ctx)
    return Diagnosis(hyps, out.summary, out.insufficient_evidence, "ready", stats, llm, None)


async def analyze_incident(
    incident_id: str,
    client: httpx.AsyncClient,
    at: datetime | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    started = time.perf_counter()
    iid = uuid.UUID(incident_id)
    async with SessionLocal() as session:
        incident = await session.scalar(
            select(Incident).where(Incident.id == iid).options(selectinload(Incident.alerts))
        )
        if incident is None:
            return {"error": "incident not found"}
        alerts = [AlertRow.from_model(a) for a in incident.alerts]
        services = list(incident.services)
        started_at = incident.started_at

    at = at or datetime.now(UTC)
    await events.reset(incident_id)
    await events.publish(incident_id, "collecting", "Collecting logs, metrics, deploys")
    raw = await collect_raw(incident_id, alerts, services, started_at, at, client)
    ctx = await assemble_context(raw)
    await events.publish(
        incident_id,
        "context_ready",
        f"Collected {len(ctx.evidence)} pieces of evidence",
        counts={
            k: len(getattr(ctx, k)) for k in ("alerts", "logs", "metrics", "deploys", "knowledge")
        },
        errors=ctx.errors,
    )

    llm: LLMResponse | None = None
    llm_error: str | None = None
    cache_info: dict[str, Any] = {"hit": False}
    cache_service = ctx.primary_service or (services[0] if services else "unknown")
    cached, similarity = await semcache.lookup(cache_service, ctx) if use_cache else (None, 0.0)
    cache_info["similarity"] = similarity
    if cached is not None:
        cache_info.update(hit=True, source_incident=cached["incident_id"])
        await events.publish(
            incident_id, "cache_hit", f"Same failure seen recently (similarity {similarity:.3f})"
        )
        hyps, citation_stats = validate_citations(
            AnalysisOut(summary=cached["summary"], hypotheses=semcache.rehydrate(cached, ctx)),
            ctx,
        )
        summary, insufficient, status = cached["summary"], False, "ready"
    else:
        await events.publish(incident_id, "llm", "Asking the model for root-cause hypotheses")
        d = await diagnose(ctx, get_gateway(), iid)
        hyps, summary, insufficient, status = d.hypotheses, d.summary, d.insufficient, d.status
        citation_stats, llm, llm_error = d.citation_stats, d.llm, d.llm_error
        if status == "ready":
            await semcache.store(cache_service, ctx, summary, hyps)
        else:
            log.warning("analysis_degraded", incident_id=incident_id, error=llm_error)

    latency_ms = int((time.perf_counter() - started) * 1000)
    analysis = {
        "summary": summary,
        "insufficient_evidence": insufficient,
        "prompt_version": PROMPT_VERSION,
        "analysed_at": at.isoformat(),
        "retrieval_query": ctx.retrieval_query,
        "primary_service": ctx.primary_service,
        "evidence": _evidence_json(ctx),
        "collector_errors": ctx.errors,
        "timings_ms": {**ctx.timings_ms, "total": latency_ms},
        "citations": citation_stats,
        "cache": cache_info,
        # raw inputs, so this exact analysis can be replayed offline (eval, regressions)
        "snapshot": raw.to_json(),
        "llm": {
            "provider": llm.provider if llm else None,
            "model": llm.model if llm else None,
            "prompt_tokens": llm.prompt_tokens if llm else None,
            "output_tokens": llm.output_tokens if llm else None,
            "latency_ms": llm.latency_ms if llm else None,
            "attempts": [asdict(a) for a in llm.attempts] if llm else [],
            "error": llm_error,
        },
    }

    async with SessionLocal() as session, session.begin():
        await session.execute(delete(Hypothesis).where(Hypothesis.incident_id == iid))
        for rank, h in enumerate(hyps, 1):
            session.add(
                Hypothesis(
                    incident_id=iid,
                    rank=rank,
                    cause=h.cause,
                    cause_label=to_label(h.origin_service, h.category)
                    if h.category != "other"
                    else None,
                    confidence=h.confidence,
                    evidence=[{"id": i} for i in h.evidence_ids],
                    next_steps=h.next_steps,
                    reasoning=h.reasoning,
                    category=h.category,
                    origin_service=h.origin_service,
                )
            )
        inc = await session.get(Incident, iid)
        assert inc is not None
        inc.status = status
        inc.analysis = analysis
        inc.latency_ms = latency_ms

    top = hyps[0].cause if hyps else "no hypothesis"
    await events.publish(
        incident_id, "done", f"Analysis {status} in {latency_ms / 1000:.1f}s: {top}", status=status
    )
    log.info(
        "analysis_done",
        incident_id=incident_id,
        status=status,
        latency_ms=latency_ms,
        provider=llm.provider if llm else None,
    )
    return {"status": status, "latency_ms": latency_ms, "hypotheses": len(hyps)}
