"""Semantic cache for analyses: the same failure firing again shouldn't cost another LLM call.

Grouping already folds an alert storm into one incident. The cache covers the next case: a
failure that resolves and re-fires (flapping), or recurs within the TTL. Key = embedding of
the failure fingerprint (alert name + masked templates of the top origin errors), compared
by cosine similarity per service.

Reused hypotheses keep only citations that map onto the NEW incident's evidence by stable
identity (log template, deploy sha, document uri, metric name), never by positional id.
"""

import json
import math
import time
from typing import Any

from prometheus_client import Counter

from app.analysis.context import Evidence, IncidentContext
from app.analysis.prompt import PROMPT_VERSION
from app.analysis.schema import HypothesisOut
from app.config import get_settings
from app.ingest.embedder import get_embedder
from app.redis_client import redis

CACHE_RESULTS = Counter("analysis_cache", "Semantic cache lookups", ["result"])
MAX_ENTRIES = 50
# Bump when retrieval/context logic changes in ways the prompt version doesn't capture.
# Entries are namespaced by both, so an improved pipeline never serves an old answer.
PIPELINE_VERSION = "p3"


def _key(service: str) -> str:
    return f"semcache:{PROMPT_VERSION}:{PIPELINE_VERSION}:{service}"


def fingerprint(ctx: IncidentContext) -> str:
    primary = ctx.alerts[0].meta.get("alertname", "") if ctx.alerts else ""
    origin = [e.meta.get("template", "") for e in ctx.logs if not e.meta.get("relayed")][:3]
    return f"{primary} | " + " | ".join(sorted(origin))


def evidence_key(e: Evidence) -> str:
    m = e.meta
    match e.kind:
        case "log":
            return f"log:{m.get('service')}:{m.get('template')}"
        case "deploy":
            return f"deploy:{m.get('git_sha')}"
        case "knowledge":
            return f"knowledge:{m.get('chunk_id')}"
        case "metric":
            return f"metric:{m.get('metric')}"
        case "alert":
            return f"alert:{m.get('alertname')}:{m.get('service')}"
    return f"{e.kind}:{e.text[:80]}"


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def lookup(service: str, ctx: IncidentContext) -> tuple[dict[str, Any] | None, float]:
    s = get_settings()
    if not s.semantic_cache_enabled or not ctx.logs:
        return None, 0.0
    vec = (await get_embedder().embed_documents([fingerprint(ctx)]))[0]
    best, best_sim = None, 0.0
    now = time.time()
    for raw in await redis.lrange(_key(service), 0, -1):  # type: ignore[misc]
        entry = json.loads(raw)
        if now - entry["at"] > s.semantic_cache_ttl_s or entry["incident_id"] == ctx.incident_id:
            continue
        sim = _cosine(vec, entry["vec"])
        if sim > best_sim:
            best, best_sim = entry, sim
    hit = best is not None and best_sim >= s.semantic_cache_threshold
    CACHE_RESULTS.labels("hit" if hit else "miss").inc()
    return (best if hit else None), round(best_sim, 4)


async def store(
    service: str, ctx: IncidentContext, summary: str, hyps: list[HypothesisOut]
) -> None:
    if not get_settings().semantic_cache_enabled or not ctx.logs:
        return
    by_id = ctx.by_id()
    entry = {
        "incident_id": ctx.incident_id,
        "at": time.time(),
        "vec": (await get_embedder().embed_documents([fingerprint(ctx)]))[0],
        "summary": summary,
        "hypotheses": [
            {
                **h.model_dump(exclude={"evidence_ids"}),
                "evidence_keys": [evidence_key(by_id[i]) for i in h.evidence_ids if i in by_id],
            }
            for h in hyps
        ],
    }
    key = _key(service)
    async with redis.pipeline(transaction=False) as p:
        p.rpush(key, json.dumps(entry))
        p.ltrim(key, -MAX_ENTRIES, -1)
        p.expire(key, get_settings().semantic_cache_ttl_s)
        await p.execute()


def rehydrate(entry: dict[str, Any], ctx: IncidentContext) -> list[HypothesisOut]:
    """Map cached citations onto this incident's evidence ids by stable key."""
    key_to_id = {evidence_key(e): e.id for e in ctx.evidence}
    out = []
    for h in entry["hypotheses"]:
        ids = [key_to_id[k] for k in h["evidence_keys"] if k in key_to_id]
        out.append(
            HypothesisOut(**{k: v for k, v in h.items() if k != "evidence_keys"}, evidence_ids=ids)
        )
    return out


async def evict(incident_id: str) -> int:
    """Remove cached answers that came from an incident a responder marked wrong."""
    removed = 0
    async for key in redis.scan_iter(match="semcache:*"):
        for raw in await redis.lrange(key, 0, -1):  # type: ignore[misc]
            if json.loads(raw)["incident_id"] == incident_id:
                removed += await redis.lrem(key, 0, raw)  # type: ignore[misc]
    return removed
