"""The two eval suites.

retrieval: 150 golden queries -> ranked documents -> Recall@k, MRR, nDCG@10 (overall and per
           query type). Relevance is per DOCUMENT, so labels stay valid across chunking changes.
replay:    frozen incident snapshots with ground-truth labels -> evidence assembly + retrieval +
           LLM, exactly as in production -> top-1/top-3 root-cause accuracy, context recall,
           citation validity, judged faithfulness, latency and tokens.
"""

import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.analysis.analyzer import diagnose
from app.analysis.context import RawInputs, assemble_context
from app.analysis.schema import to_label
from app.db import SessionLocal
from app.evaluation import metrics as M
from app.evaluation.judge import SCORE, judge_faithfulness
from app.llm.gateway import LLMGateway
from app.models import Chunk, Document
from app.retrieval.engine import retrieve
from app.retrieval.types import Filters, RetrievalConfig

DOCS_PER_QUERY = 10
CHUNKS_FETCHED = 40  # enough chunks to fill 10 distinct documents under any per-doc cap


async def document_titles() -> dict[str, str]:
    """uri -> title of every searchable document."""
    async with SessionLocal() as s:
        rows = await s.execute(
            select(Document.uri, Document.title)
            .where(Document.id.in_(select(Chunk.document_id)))
            .distinct()
        )
    return {uri: title for uri, title in rows.all()}


def resolve(labels: list[str], docs: dict[str, str]) -> set[str]:
    """Relevance labels are substrings of a document's path or title."""
    return {uri for uri, title in docs.items() for lbl in labels if lbl in uri or lbl in title}


# ---------------------------------------------------------------- retrieval suite


async def run_retrieval(
    cfg: RetrievalConfig, golden: list[dict[str, Any]], docs: dict[str, str]
) -> dict[str, Any]:
    run_cfg = cfg.model_copy(update={"k": CHUNKS_FETCHED})
    per_query = []
    for q in golden:
        relevant = resolve(q["relevant"], docs)
        start = time.perf_counter()
        async with SessionLocal() as session:
            res = await retrieve(session, q["q"], run_cfg, Filters())
        latency = (time.perf_counter() - start) * 1000
        ranked = list(dict.fromkeys(h.uri for h in res.hits))[:DOCS_PER_QUERY]
        per_query.append(
            {
                "id": q["id"],
                "type": q["type"],
                "recall@3": M.recall_at_k(ranked, relevant, 3),
                "recall@5": M.recall_at_k(ranked, relevant, 5),
                "recall@10": M.recall_at_k(ranked, relevant, 10),
                "rr": M.reciprocal_rank(ranked, relevant),
                "ndcg@10": M.ndcg_at_k(ranked, relevant, 10),
                "latency_ms": latency,
                "top": ranked[:3],
            }
        )

    def agg(rows: list[dict[str, Any]]) -> dict[str, float]:
        return {
            "n": len(rows),
            "recall_at_3": M.mean([r["recall@3"] for r in rows]),
            "recall_at_5": M.mean([r["recall@5"] for r in rows]),
            "recall_at_10": M.mean([r["recall@10"] for r in rows]),
            "mrr": M.mean([r["rr"] for r in rows]),
            "ndcg_at_10": M.mean([r["ndcg@10"] for r in rows]),
            "latency_p50_ms": M.percentile([r["latency_ms"] for r in rows], 50),
            "latency_p95_ms": M.percentile([r["latency_ms"] for r in rows], 95),
        }

    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in per_query:
        by_type[r["type"]].append(r)
    misses = [r for r in per_query if r["rr"] == 0]
    return {
        "overall": agg(per_query),
        "by_type": {t: agg(rows) for t, rows in sorted(by_type.items())},
        "misses": [{"id": r["id"], "top": r["top"]} for r in misses],
    }


# ---------------------------------------------------------------- replay suite


@dataclass
class CaseResult:
    id: str
    scenario: str
    label: str
    decoys: list[str]
    predicted: list[str]
    top1: bool
    top3: bool
    status: str
    context_recall: float
    citation_validity: float | None
    faithfulness: float | None
    llm_latency_ms: int | None
    prompt_tokens: int | None
    output_tokens: int | None
    judge_note: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def load_cases(directory: Path, pattern: str = "*") -> list[dict[str, Any]]:
    return [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob(f"{pattern}.json"))
    ]


async def run_replay(
    analysis_retrieval: RetrievalConfig,
    cases: list[dict[str, Any]],
    gateway: LLMGateway,
    judge: LLMGateway | None,
    relevance: dict[str, list[str]],
    docs: dict[str, str],
    analyzer: str = "pipeline",
    agent_model: str | None = None,
) -> dict[str, Any]:
    results: list[CaseResult] = []
    for case in cases:
        raw = RawInputs.from_json(case["snapshot"])
        ctx = await assemble_context(raw, analysis_retrieval)
        agent_info: dict[str, Any] = {}
        if analyzer == "agent":
            from app.agent.graph import agent_diagnose  # optional dependency path

            d, agent_info = await agent_diagnose(ctx, gateway, agent_model)
        else:
            d = await diagnose(ctx, gateway)
        predicted = [
            to_label(h.origin_service, h.category) for h in d.hypotheses if h.category != "other"
        ]
        wanted = resolve(relevance.get(case["label"], []), docs)
        got = {str(e.meta.get("uri")) for e in ctx.knowledge}
        faith = note = None
        if judge is not None and d.status == "ready" and d.hypotheses:
            v = await judge_faithfulness(judge, d.hypotheses[0], ctx.by_id())
            faith, note = SCORE[v.verdict], f"{v.verdict}: {v.explanation}"
        results.append(
            CaseResult(
                id=case["id"],
                scenario=case["scenario"],
                label=case["label"],
                decoys=case.get("decoys", []),
                predicted=predicted,
                top1=predicted[:1] == [case["label"]],
                top3=case["label"] in predicted[:3],
                status=d.status,
                context_recall=len(got & wanted) / len(wanted) if wanted else 0.0,
                citation_validity=d.citation_stats.get("citation_validity"),
                faithfulness=faith,
                llm_latency_ms=d.llm.latency_ms if d.llm else None,
                prompt_tokens=d.llm.prompt_tokens if d.llm else None,
                output_tokens=d.llm.output_tokens if d.llm else None,
                judge_note=note,
                extra={
                    "primary_service": ctx.primary_service,
                    "agent": agent_info,
                    "retrieval_query": ctx.retrieval_query,
                    # full hypotheses + cited evidence: needed for judge calibration
                    "hypotheses": [
                        {
                            "cause": h.cause,
                            "reasoning": h.reasoning,
                            "label": to_label(h.origin_service, h.category),
                            "confidence": h.confidence,
                            "evidence": [
                                {"id": e.id, "kind": e.kind, "text": e.text}
                                for e in ctx.evidence
                                if e.id in h.evidence_ids
                            ],
                        }
                        for h in d.hypotheses
                    ],
                },
            )
        )

    def acc(rows: list[CaseResult], attr: str) -> float:
        return M.mean([1.0 if getattr(r, attr) else 0.0 for r in rows])

    def present(vals: list[float | None]) -> list[float]:
        return [v for v in vals if v is not None]

    by_scenario: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by_scenario[r.scenario].append(r)
    decoy_cases = [r for r in results if r.decoys]
    lat = present([float(r.llm_latency_ms) if r.llm_latency_ms else None for r in results])
    return {
        "overall": {
            "n": len(results),
            "top1_accuracy": acc(results, "top1"),
            "top3_accuracy": acc(results, "top3"),
            "decoy_top1_accuracy": acc(decoy_cases, "top1") if decoy_cases else None,
            "context_recall": M.mean([r.context_recall for r in results]),
            "citation_validity": M.mean(present([r.citation_validity for r in results])),
            "faithfulness": M.mean(present([r.faithfulness for r in results]))
            if judge is not None
            else None,
            "degraded": sum(r.status != "ready" for r in results),
            "llm_latency_p50_ms": M.percentile(lat, 50),
            "llm_latency_p95_ms": M.percentile(lat, 95),
            "prompt_tokens_mean": M.mean(
                present([float(r.prompt_tokens) if r.prompt_tokens else None for r in results])
            ),
        },
        "by_scenario": {
            s: {"n": len(rows), "top1": acc(rows, "top1"), "top3": acc(rows, "top3")}
            for s, rows in sorted(by_scenario.items())
        },
        "cases": [r.__dict__ for r in results],
    }
