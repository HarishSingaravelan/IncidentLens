"""Keyword retrieval: Postgres full-text search for candidates, BM25 for ranking.

Why not just ts_rank? Postgres' ts_rank/ts_rank_cd have no inverse document frequency: a
match on "payments" (in hundreds of chunks) counts as much as "queuepool" (in five). For
incident queries the rare identifiers ARE the signal. So:

  1. GIN index + OR-tsquery fetch candidates (any query term matches), cheap
  2. rescore candidates with Okapi BM25 using document frequencies from ts_stat()

Corpus statistics are cached in-process and refreshed every few minutes. At much larger
scale they'd live in a materialised view refreshed after ingestion; same scoring code.
"""

import math
import re
import time
from dataclasses import dataclass

from sqlalchemy import Text, cast, func, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document
from app.retrieval.dense import to_scored
from app.retrieval.types import Filters, ScoredChunk

K1 = 1.2
B = 0.75
STATS_TTL_S = 300

_TSV_ENTRY = re.compile(r"'((?:[^']|'')+)'(?::([\d,A-D]+))?")


@dataclass
class CorpusStats:
    n_docs: int
    avg_len: float
    df: dict[str, int]
    loaded_at: float


_stats: CorpusStats | None = None


async def corpus_stats(session: AsyncSession, force: bool = False) -> CorpusStats:
    global _stats
    if _stats and not force and time.monotonic() - _stats.loaded_at < STATS_TTL_S:
        return _stats
    rows = (
        await session.execute(
            text("SELECT word, ndoc, nentry FROM ts_stat('SELECT tsv FROM chunks')")
        )
    ).all()
    n = await session.scalar(select(func.count()).select_from(Chunk)) or 0
    total_terms = sum(r.nentry for r in rows)
    _stats = CorpusStats(
        n_docs=n,
        avg_len=(total_terms / n) if n else 1.0,
        df={r.word: r.ndoc for r in rows},
        loaded_at=time.monotonic(),
    )
    return _stats


def invalidate_stats() -> None:
    global _stats
    _stats = None


def parse_tsvector(tsv: str) -> dict[str, int]:
    """ "'pool':3,7 'queuepool':5" -> {"pool": 2, "queuepool": 1} (term frequencies)."""
    tf: dict[str, int] = {}
    for m in _TSV_ENTRY.finditer(tsv):
        term = m.group(1).replace("''", "'")
        tf[term] = len(m.group(2).split(",")) if m.group(2) else 1
    return tf


def bm25(query_terms: list[str], tf: dict[str, int], stats: CorpusStats) -> float:
    doc_len = sum(tf.values())
    score = 0.0
    for term in query_terms:
        f = tf.get(term)
        if not f:
            continue
        df = stats.df.get(term, 0)
        idf = math.log((stats.n_docs - df + 0.5) / (df + 0.5) + 1)
        score += idf * f * (K1 + 1) / (f + K1 * (1 - B + B * doc_len / stats.avg_len))
    return score


async def query_lexemes(session: AsyncSession, query: str) -> list[str]:
    """Normalise the query exactly like the indexed text (english stemming, stopwords)."""
    rows = await session.scalars(
        select(func.unnest(func.tsvector_to_array(func.to_tsvector("english", query))))
    )
    return list(rows)


def or_tsquery(lexemes: list[str]) -> str:
    # 'simple' config downstream: lexemes are already stemmed, don't stem twice
    return " | ".join("'" + lx.replace("'", "''") + "'" for lx in lexemes)


async def sparse_search(
    session: AsyncSession,
    query: str,
    k: int = 10,
    filters: Filters | None = None,
    candidates: int = 300,
) -> list[ScoredChunk]:
    lexemes = await query_lexemes(session, query)
    if not lexemes:
        return []
    stats = await corpus_stats(session)
    tsq = func.to_tsquery("simple", or_tsquery(lexemes))
    stmt = (
        select(Chunk, Document.title, Document.uri, literal_column("0").label("score"))
        .add_columns(cast(Chunk.tsv, Text).label("tsv_text"))
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.tsv.op("@@")(tsq), *(filters or Filters()).clauses())
        .order_by(func.ts_rank_cd(Chunk.tsv, tsq).desc())
        .limit(candidates)
    )
    rows = (await session.execute(stmt)).all()
    hits = to_scored([r[:4] for r in rows])
    for h, row in zip(hits, rows, strict=True):
        h.score = round(bm25(lexemes, parse_tsvector(row.tsv_text), stats), 4)
    hits.sort(key=lambda h: h.score, reverse=True)
    hits = hits[:k]
    for rank, h in enumerate(hits, 1):
        h.trace.update(sparse_rank=rank, sparse_score=h.score)
    return hits
