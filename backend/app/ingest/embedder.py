"""Embedding providers behind one interface (plan E2 compares them).

- fastembed: ONNX runtime on CPU. No PyTorch, so the Docker image stays small. Default.
- ollama: HTTP to a local Ollama server (e.g. nomic-embed-text).
"""

import asyncio
import time
from functools import lru_cache
from typing import Protocol

import httpx
from prometheus_client import Histogram

from app.config import get_settings

EMBED_LATENCY = Histogram(
    "embedding_batch_seconds",
    "Time to embed one batch",
    ["provider", "kind"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)

# Asymmetric retrieval models expect an instruction/prefix on the query side only.
QUERY_PREFIX = {
    "BAAI/bge-small-en-v1.5": "Represent this sentence for searching relevant passages: ",
    "BAAI/bge-base-en-v1.5": "Represent this sentence for searching relevant passages: ",
    "BAAI/bge-large-en-v1.5": "Represent this sentence for searching relevant passages: ",
    "nomic-embed-text": "search_query: ",
}
DOC_PREFIX = {"nomic-embed-text": "search_document: "}


class Embedder(Protocol):
    name: str
    dim: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model: str, dim: int, cache_dir: str, batch_size: int = 32) -> None:
        from fastembed import TextEmbedding  # heavy import: only when used

        self.name = model
        self.dim = dim
        self.batch_size = batch_size
        self._model = TextEmbedding(
            model_name=model, cache_dir=cache_dir, threads=get_settings().onnx_threads
        )
        # onnxruntime releases the GIL, but one model instance is not re-entrant
        self._lock = asyncio.Lock()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts, batch_size=self.batch_size)]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        start = time.perf_counter()
        async with self._lock:
            out = await asyncio.to_thread(self._embed, texts)
        EMBED_LATENCY.labels("fastembed", "documents").observe(time.perf_counter() - start)
        return out

    async def embed_query(self, text: str) -> list[float]:
        start = time.perf_counter()
        async with self._lock:
            out = await asyncio.to_thread(self._embed, [QUERY_PREFIX.get(self.name, "") + text])
        EMBED_LATENCY.labels("fastembed", "query").observe(time.perf_counter() - start)
        return out[0]


class OllamaEmbedder:
    def __init__(self, model: str, dim: int, base_url: str) -> None:
        self.name = model
        self.dim = dim
        self._client = httpx.AsyncClient(base_url=base_url, timeout=60)

    async def _embed(self, texts: list[str], kind: str) -> list[list[float]]:
        start = time.perf_counter()
        r = await self._client.post("/api/embed", json={"model": self.name, "input": texts})
        r.raise_for_status()
        EMBED_LATENCY.labels("ollama", kind).observe(time.perf_counter() - start)
        return r.json()["embeddings"]  # type: ignore[no-any-return]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        prefix = DOC_PREFIX.get(self.name, "")
        return await self._embed([prefix + t for t in texts], "documents")

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([QUERY_PREFIX.get(self.name, "") + text], "query"))[0]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_provider == "ollama":
        return OllamaEmbedder(s.ollama_embedding_model, s.embedding_dim, s.ollama_base_url)
    return FastEmbedEmbedder(
        s.embedding_model, s.embedding_dim, s.model_cache_dir, s.embedding_batch_size
    )
