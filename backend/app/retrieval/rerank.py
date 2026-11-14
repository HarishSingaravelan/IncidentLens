"""Cross-encoder reranking (plan E4).

Bi-encoders (embeddings) score query and chunk independently; a cross-encoder reads them
together, which is far more accurate but costs one model call per (query, chunk) pair. So it
only runs on the top-N fused candidates.
"""

import asyncio
import time
from functools import lru_cache

from prometheus_client import Histogram

from app.config import get_settings
from app.retrieval.types import ScoredChunk

RERANK_LATENCY = Histogram(
    "rerank_seconds",
    "Cross-encoder rerank latency",
    ["model"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)


class Reranker:
    def __init__(self, model: str, cache_dir: str) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model = model
        self._enc = TextCrossEncoder(
            model_name=model, cache_dir=cache_dir, threads=get_settings().onnx_threads
        )
        self._lock = asyncio.Lock()

    def _score(self, query: str, docs: list[str]) -> list[float]:
        return [float(s) for s in self._enc.rerank(query, docs)]

    async def rerank(self, query: str, hits: list[ScoredChunk]) -> list[ScoredChunk]:
        if not hits:
            return hits
        start = time.perf_counter()
        async with self._lock:
            scores = await asyncio.to_thread(self._score, query, [h.text for h in hits])
        RERANK_LATENCY.labels(self.model).observe(time.perf_counter() - start)
        for h, s in zip(hits, scores, strict=True):
            h.trace["rerank_score"] = round(s, 4)
            h.score = round(s, 4)
        return sorted(hits, key=lambda h: h.score, reverse=True)


@lru_cache
def get_reranker(model: str) -> Reranker:
    return Reranker(model, get_settings().model_cache_dir)
