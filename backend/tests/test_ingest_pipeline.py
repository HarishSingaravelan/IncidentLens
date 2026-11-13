import hashlib
import math
import re
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.ingest import pipeline
from app.models import Chunk, Document
from app.retrieval import dense
from app.retrieval.types import Filters

DIM = get_settings().embedding_dim


class FakeEmbedder:
    """Deterministic hashed bag-of-words: similar words -> similar vectors. No model download."""

    name = "fake"
    dim = DIM

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * DIM
        for w in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


@pytest.fixture
def fake_embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbedder:
    e = FakeEmbedder()
    monkeypatch.setattr(pipeline, "get_embedder", lambda: e)
    monkeypatch.setattr(dense, "get_embedder", lambda: e)
    return e


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    (tmp_path / "runbooks").mkdir()
    (tmp_path / "runbooks" / "pool.md").write_text(
        "---\ntitle: DBPoolSaturated\nservices: [payments]\n---\n# DBPoolSaturated\n\n"
        "## Symptoms\nQueuePool limit reached, connection timed out.\n\n"
        "## Mitigation\nRoll back the deploy that leaks connections.\n"
    )
    (tmp_path / "runbooks" / "cache.md").write_text(
        "---\ntitle: CacheHitRateLow\nservices: [orders]\n---\n# CacheHitRateLow\n\n"
        "## Symptoms\nRedis evicted keys, catalogue cache misses, inventory overloaded.\n"
    )
    (tmp_path / "runbooks" / "README.md").write_text("# ignored\n")
    return tmp_path


async def _count(model: type) -> int:
    async with SessionLocal() as s:
        return await s.scalar(select(func.count()).select_from(model)) or 0


async def test_ingest_is_idempotent_and_versions_changes(
    db: None, kb: Path, fake_embedder: FakeEmbedder
) -> None:
    r1 = await pipeline.ingest_paths([kb / "runbooks"], kb)
    assert (r1.created, r1.updated, r1.unchanged, r1.failed) == (2, 0, 0, 0)
    chunks_after_first = await _count(Chunk)
    assert chunks_after_first == 2  # tiny sibling sections are merged into one chunk per doc

    r2 = await pipeline.ingest_paths([kb / "runbooks"], kb)
    assert (r2.created, r2.updated, r2.unchanged) == (0, 0, 2)
    assert await _count(Chunk) == chunks_after_first

    (kb / "runbooks" / "cache.md").write_text(
        "---\ntitle: CacheHitRateLow\nservices: [orders]\n---\n# CacheHitRateLow\n\nRewritten.\n"
    )
    r3 = await pipeline.ingest_paths([kb / "runbooks"], kb)
    assert (r3.updated, r3.unchanged) == (1, 1)
    assert await _count(Document) == 3  # version history kept
    async with SessionLocal() as s:
        texts = (await s.scalars(select(Chunk.text))).all()
    assert not any("evicted" in t for t in texts)  # old version no longer searchable
    assert any("Rewritten" in t for t in texts)


async def test_bad_file_does_not_stop_batch(
    db: None, kb: Path, fake_embedder: FakeEmbedder
) -> None:
    (kb / "runbooks" / "broken.md").write_text("---\ntitle: [unclosed\n---\nbody\n")
    r = await pipeline.ingest_paths([kb / "runbooks"], kb)
    assert r.failed == 1 and r.created == 2
    assert "broken.md" in r.errors[0]


async def test_dense_search_ranks_relevant_chunk_first(
    db: None, kb: Path, fake_embedder: FakeEmbedder
) -> None:
    await pipeline.ingest_paths([kb / "runbooks"], kb)
    async with SessionLocal() as s:
        hits = await dense.dense_search(s, "queuepool connection timed out", k=3)
        assert hits[0].title == "DBPoolSaturated"
        only_orders = await dense.dense_search(
            s, "connection", k=10, filters=Filters(service="orders")
        )
    assert {h.title for h in only_orders} == {"CacheHitRateLow"}


async def test_reindex_prunes_deleted_files(
    db: None, kb: Path, fake_embedder: FakeEmbedder
) -> None:
    await pipeline.ingest_paths([kb / "runbooks"], kb)
    (kb / "runbooks" / "cache.md").unlink()
    r = await pipeline.ingest_paths([kb / "runbooks"], kb)
    assert r.pruned == 1
    async with SessionLocal() as s:
        hits = await dense.dense_search(s, "redis evicted catalogue cache", k=10)
    assert all(h.uri != "runbooks/cache.md" for h in hits)
