"""Dense (vector) retrieval with pgvector HNSW."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.embedder import get_embedder
from app.models import Chunk, Document
from app.retrieval.types import Filters, ScoredChunk


def to_scored(rows: Sequence[Any]) -> list[ScoredChunk]:
    """rows of (Chunk, title, uri, score)."""
    out = []
    for row in rows:
        c, title, uri, score = row[0], row[1], row[2], row[3]
        out.append(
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
        )
    return out


async def dense_search(
    session: AsyncSession,
    query: str,
    k: int = 10,
    filters: Filters | None = None,
    ef_search: int = 40,
) -> list[ScoredChunk]:
    vec = await get_embedder().embed_query(query)
    # HNSW candidate list size: higher = better recall, slower (plan E7)
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))
    distance = Chunk.embedding.cosine_distance(vec)
    stmt = (
        select(Chunk, Document.title, Document.uri, (1 - distance).label("score"))
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.embedding.is_not(None), *(filters or Filters()).clauses())
        .order_by(distance)
        .limit(k)
    )
    hits = to_scored((await session.execute(stmt)).all())
    for rank, h in enumerate(hits, 1):
        h.trace.update(dense_rank=rank, dense_score=h.score)
    return hits
