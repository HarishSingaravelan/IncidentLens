"""Dense (vector) retrieval over chunks with pgvector. Phase 4 adds BM25, fusion and reranking."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.embedder import get_embedder
from app.models import Chunk, Document


@dataclass
class ScoredChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    uri: str
    source_type: str
    text: str
    score: float
    event_time: datetime | None = None
    meta: dict[str, Any] = field(default_factory=dict)


async def dense_search(
    session: AsyncSession,
    query: str,
    k: int = 10,
    source_type: str | None = None,
    service: str | None = None,
    ef_search: int = 40,
) -> list[ScoredChunk]:
    vec = await get_embedder().embed_query(query)
    # HNSW candidate list size: higher = better recall, slower (plan E7)
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))

    distance = Chunk.embedding.cosine_distance(vec)
    stmt = (
        select(Chunk, Document.title, Document.uri, (1 - distance).label("score"))
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    )
    if source_type:
        stmt = stmt.where(Chunk.source_type == source_type)
    if service:
        # docs owned by the service, or docs that list it among several services
        stmt = stmt.where((Chunk.service == service) | Chunk.meta["services"].contains([service]))

    rows = (await session.execute(stmt)).all()
    return [
        ScoredChunk(
            chunk_id=c.id,
            document_id=c.document_id,
            title=title,
            uri=uri,
            source_type=c.source_type,
            text=c.text,
            score=round(float(score), 4),
            event_time=c.event_time,
            meta=c.meta,
        )
        for c, title, uri, score in rows
    ]
