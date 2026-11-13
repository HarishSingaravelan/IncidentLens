"""Retrieval engine: one entry point, every stage switchable by RetrievalConfig.

dense ─┐
       ├─ RRF fusion ─ cap per document ─ [cross-encoder rerank] ─ top k
sparse ┘
"""

import time
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.retrieval.dense import dense_search
from app.retrieval.fusion import cap_per_document, reciprocal_rank_fusion
from app.retrieval.rerank import get_reranker
from app.retrieval.sparse import sparse_search
from app.retrieval.types import Filters, RetrievalConfig, ScoredChunk


@dataclass
class RetrievalResult:
    hits: list[ScoredChunk]
    timings_ms: dict[str, float] = field(default_factory=dict)


async def retrieve(
    session: AsyncSession,
    query: str,
    cfg: RetrievalConfig | None = None,
    filters: Filters | None = None,
) -> RetrievalResult:
    cfg = cfg or RetrievalConfig()
    timings: dict[str, float] = {}

    def lap(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round((now - since) * 1000, 1)
        return now

    t = time.perf_counter()
    dense: list[ScoredChunk] = []
    sparse: list[ScoredChunk] = []
    # sequential on purpose: one AsyncSession can't run two queries concurrently
    if cfg.mode in ("dense", "hybrid"):
        dense = await dense_search(session, query, cfg.candidates, filters, cfg.ef_search)
        t = lap("dense", t)
    if cfg.mode in ("sparse", "hybrid"):
        sparse = await sparse_search(session, query, cfg.candidates, filters)
        t = lap("sparse", t)

    if cfg.mode == "hybrid":
        by_id = {h.chunk_id: h for h in dense}
        for h in sparse:
            if h.chunk_id in by_id:
                by_id[h.chunk_id].trace.update(h.trace)
            else:
                by_id[h.chunk_id] = h
        fused = reciprocal_rank_fusion(
            [[h.chunk_id for h in dense], [h.chunk_id for h in sparse]],
            k=cfg.rrf_k,
            weights=[cfg.dense_weight, cfg.sparse_weight],
        )
        ranked = []
        for cid, score in fused:
            hit = by_id[cid]
            hit.score = round(score, 6)
            hit.trace["rrf_score"] = hit.score
            ranked.append(hit)
        t = lap("fusion", t)
    else:
        ranked = dense or sparse

    ranked = cap_per_document(ranked, cfg.max_per_doc)

    if cfg.rerank:
        head = await get_reranker(cfg.rerank_model).rerank(query, ranked[: cfg.rerank_top_n])
        ranked = head + ranked[cfg.rerank_top_n :]
        t = lap("rerank", t)

    hits = ranked[: cfg.k]
    for rank, h in enumerate(hits, 1):
        h.trace["final_rank"] = rank
    timings["total"] = round(sum(v for k, v in timings.items() if k != "total"), 1)
    return RetrievalResult(hits=hits, timings_ms=timings)
