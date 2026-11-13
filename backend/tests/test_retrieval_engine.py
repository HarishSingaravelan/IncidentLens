"""Retrieval against a real Postgres (pgvector + full-text), with the fake embedder."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.db import SessionLocal
from app.ingest import pipeline
from app.retrieval import dense, sparse
from app.retrieval.engine import retrieve
from app.retrieval.types import Filters, RetrievalConfig
from tests.test_ingest_pipeline import FakeEmbedder

DOCS = {
    "runbooks/pool.md": (
        "---\ntitle: DBPoolSaturated\nservices: [payments]\n---\n# DBPoolSaturated\n\n"
        "## Symptoms\nRequests fail with QueuePool limit reached. Payments payments payments.\n"
    ),
    "runbooks/latency.md": (
        "---\ntitle: HighLatency\nservices: [payments]\n---\n# HighLatency\n\n"
        "## Triage\nPayments latency payments slow payments requests payments.\n"
    ),
    "runbooks/provider.md": (
        "---\ntitle: Provider outage\nservices: [payments]\n---\n# Provider outage\n\n"
        "## Recognise\nPayments provider timeouts; payments payments.\n"
    ),
    "postmortems/internal/old.md": (
        "---\ntitle: Old pool leak\ndate: 2025-01-01\nservices: [payments]\n---\n# Old\n\n"
        "## Summary\nQueuePool exhausted by leaked transactions.\n"
    ),
    "postmortems/internal/new.md": (
        "---\ntitle: New pool leak\ndate: 2026-06-01\nservices: [payments]\n---\n# New\n\n"
        "## Summary\nQueuePool exhausted again by a retry loop.\n"
    ),
}


@pytest.fixture
async def corpus(db: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    e = FakeEmbedder()
    monkeypatch.setattr(pipeline, "get_embedder", lambda: e)
    monkeypatch.setattr(dense, "get_embedder", lambda: e)
    for rel, body in DOCS.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body)
    await pipeline.ingest_paths([tmp_path / "runbooks", tmp_path / "postmortems"], tmp_path)
    sparse.invalidate_stats()


async def test_sparse_bm25_ranks_rare_identifier_first(corpus: None) -> None:
    async with SessionLocal() as s:
        hits = await sparse.sparse_search(s, "payments QueuePool", k=5)
    titles = [h.title for h in hits]
    # 'payments' is everywhere (low idf); 'queuepool' is rare and decides the ranking
    assert set(titles[:3]) == {"DBPoolSaturated", "Old pool leak", "New pool leak"}
    assert hits[0].trace["sparse_rank"] == 1


async def test_sparse_no_matching_terms(corpus: None) -> None:
    async with SessionLocal() as s:
        assert await sparse.sparse_search(s, "kubernetes", k=5) == []
        assert await sparse.sparse_search(s, "the and of", k=5) == []  # only stopwords


async def test_hybrid_fuses_and_traces(corpus: None) -> None:
    async with SessionLocal() as s:
        res = await retrieve(s, "QueuePool limit reached", RetrievalConfig(mode="hybrid", k=3))
    top = res.hits[0]
    assert top.title in {"DBPoolSaturated", "Old pool leak", "New pool leak"}
    assert {"dense_rank", "sparse_rank", "rrf_score", "final_rank"} <= set(top.trace)
    assert {"dense", "sparse", "fusion", "total"} <= set(res.timings_ms)


async def test_as_of_hides_future_postmortems(corpus: None) -> None:
    replay_time = datetime(2026, 1, 1, tzinfo=UTC)
    async with SessionLocal() as s:
        res = await retrieve(
            s,
            "QueuePool exhausted",
            RetrievalConfig(k=10, max_per_doc=0),
            Filters(as_of=replay_time),
        )
    titles = {h.title for h in res.hits}
    assert "Old pool leak" in titles
    assert "New pool leak" not in titles  # written after the replayed incident
    assert "DBPoolSaturated" in titles  # undated runbooks are always visible


async def test_alert_search_endpoint(corpus: None, client: AsyncClient) -> None:
    r = await client.post(
        "/api/search/alert",
        json={
            "alertname": "DBPoolSaturated",
            "labels": {"service": "payments"},
            "annotations": {"summary": "payments: DB pool 100% in use"},
            "logs": [
                {"service": "payments", "level": "error", "msg": "request failed"},
                {
                    "service": "payments",
                    "level": "error",
                    "msg": "QueuePool limit of size 8 overflow 0 reached",
                    "error": "sqlalchemy.exc.TimeoutError: QueuePool limit of size 8",
                },
            ],
            "config": {"k": 3},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert "QueuePool limit of size 8" in body["query"]
    assert body["signatures"][0].startswith("payments: QueuePool limit")
    assert len(body["hits"]) == 3
