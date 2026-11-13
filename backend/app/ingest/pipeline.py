"""Ingestion pipeline: files -> parse -> chunk -> embed -> upsert. Idempotent by content hash.

- unchanged file (same uri + hash as latest version): skipped, no embedding cost
- changed file: new document version; the previous version's chunks are deleted so only
  the latest content is searchable, while the documents table keeps version history
"""

import time
from dataclasses import dataclass, field
from pathlib import Path

import structlog
from prometheus_client import Counter
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import SessionLocal
from app.ingest.chunkers import get_chunker
from app.ingest.embedder import Embedder, get_embedder
from app.ingest.parsers import ParsedDoc, parse_markdown
from app.models import Chunk, Document

log = structlog.get_logger()

DOCS_INGESTED = Counter("ingest_documents", "Documents processed", ["result"])
CHUNKS_WRITTEN = Counter("ingest_chunks", "Chunks embedded and stored")

SUPPORTED = {".md", ".markdown"}


@dataclass
class IngestReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    chunks: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)


def discover(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files.extend(f for f in sorted(p.rglob("*")) if f.suffix in SUPPORTED)
        elif p.suffix in SUPPORTED:
            files.append(p)
    return [f for f in files if f.name.lower() != "readme.md"]


async def ingest_doc(session: AsyncSession, doc: ParsedDoc, embedder: Embedder) -> str:
    latest = await session.scalar(
        select(Document).where(Document.uri == doc.uri).order_by(Document.version.desc()).limit(1)
    )
    if latest is not None and latest.content_hash == doc.content_hash:
        return "unchanged"

    s = get_settings()
    drafts = get_chunker(s.chunker)(doc, s.chunk_size, s.chunk_overlap)
    vectors = await embedder.embed_documents([d.text for d in drafts]) if drafts else []

    if latest is not None:
        # only the newest version stays searchable
        old_ids = select(Document.id).where(Document.uri == doc.uri)
        await session.execute(delete(Chunk).where(Chunk.document_id.in_(old_ids)))

    document = Document(
        source_type=doc.source_type,
        service=doc.service,
        title=doc.title,
        uri=doc.uri,
        content_hash=doc.content_hash,
        version=(latest.version + 1) if latest else 1,
        valid_from=doc.event_time,
    )
    session.add(document)
    await session.flush()

    session.add_all(
        Chunk(
            document_id=document.id,
            ord=i,
            text=draft.text,
            tokens=draft.tokens,
            embedding=vec,
            service=doc.service,
            source_type=doc.source_type,
            event_time=doc.event_time,
            meta={**draft.meta, "services": doc.services, **_doc_meta(doc)},
        )
        for i, (draft, vec) in enumerate(zip(drafts, vectors, strict=True))
    )
    CHUNKS_WRITTEN.inc(len(drafts))
    return "updated" if latest else "created"


def _doc_meta(doc: ParsedDoc) -> dict[str, object]:
    keep = ("id", "alert", "category", "severity", "origin", "organisation", "source")
    return {k: doc.meta[k] for k in keep if k in doc.meta}


async def ingest_paths(paths: list[Path], root: Path | None = None) -> IngestReport:
    root = root or Path(get_settings().data_dir)
    embedder = get_embedder()
    report = IngestReport()
    start = time.perf_counter()

    for f in discover(paths):
        try:
            doc = parse_markdown(f, root)
            async with SessionLocal() as session, session.begin():
                result = await ingest_doc(session, doc, embedder)
        except Exception as e:  # one bad file must not stop the batch
            report.failed += 1
            report.errors.append(f"{f}: {e}")
            DOCS_INGESTED.labels("failed").inc()
            log.exception("ingest_failed", file=str(f))
            continue
        DOCS_INGESTED.labels(result).inc()
        setattr(report, result, getattr(report, result) + 1)

    async with SessionLocal() as session:
        report.chunks = await session.scalar(select(func.count()).select_from(Chunk)) or 0
    report.seconds = round(time.perf_counter() - start, 2)
    log.info("ingest_done", **{k: v for k, v in report.__dict__.items() if k != "errors"})
    return report
