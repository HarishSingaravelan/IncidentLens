"""Knowledge base API: list documents, upload, reindex (async via worker), search."""

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from arq.jobs import Job, JobStatus
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Admin, Viewer
from app.config import get_settings
from app.db import get_session
from app.models import Chunk, Document
from app.queue import get_queue
from app.retrieval.engine import retrieve
from app.retrieval.query_builder import AlertContext, build_query
from app.retrieval.signatures import mine_signatures
from app.retrieval.types import Filters, RetrievalConfig, ScoredChunk

router = APIRouter(tags=["knowledge"])
Session = Annotated[AsyncSession, Depends(get_session)]

MAX_UPLOAD_BYTES = 1_000_000
UPLOAD_KINDS = {"runbook": "runbooks", "postmortem": "postmortems/uploaded"}


class DocumentOut(BaseModel):
    id: str
    title: str
    uri: str
    source_type: str
    service: str | None
    version: int
    chunks: int
    created_at: datetime


class JobOut(BaseModel):
    job_id: str
    status: str
    result: Any = None


class SearchHit(BaseModel):
    chunk_id: str
    title: str
    uri: str
    source_type: str
    score: float
    text: str
    section: str | None = None
    trace: dict[str, float] = {}


class SearchResponse(BaseModel):
    query: str
    config: RetrievalConfig
    timings_ms: dict[str, float]
    hits: list[SearchHit]


class AlertSearchIn(BaseModel):
    """An alert plus (optionally) the log records around it, as the copilot will see them."""

    alertname: str
    service: str | None = None
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}
    starts_at: datetime | None = None
    logs: list[dict[str, Any]] = []
    config: RetrievalConfig = RetrievalConfig()


class AlertSearchResponse(SearchResponse):
    signatures: list[str]


def _hit(h: ScoredChunk) -> SearchHit:
    return SearchHit(
        chunk_id=str(h.chunk_id),
        title=h.title,
        uri=h.uri,
        source_type=h.source_type,
        score=h.score,
        text=h.text,
        section=h.meta.get("section"),
        trace=h.trace,
    )


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(
    _: Viewer,
    session: Session,
    source_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[DocumentOut]:
    chunk_count = (
        select(Chunk.document_id, func.count().label("n")).group_by(Chunk.document_id).subquery()
    )
    stmt = (
        select(Document, func.coalesce(chunk_count.c.n, 0))
        .outerjoin(chunk_count, chunk_count.c.document_id == Document.id)
        .where(chunk_count.c.n > 0)  # only searchable (latest) versions
        .order_by(Document.source_type, Document.title)
        .limit(limit)
    )
    if source_type:
        stmt = stmt.where(Document.source_type == source_type)
    return [
        DocumentOut(
            id=str(d.id),
            title=d.title,
            uri=d.uri,
            source_type=d.source_type,
            service=d.service,
            version=d.version,
            chunks=n,
            created_at=d.created_at,
        )
        for d, n in (await session.execute(stmt)).all()
    ]


@router.post("/documents", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(_: Admin, file: UploadFile, kind: str = "runbook") -> JobOut:
    """Save a markdown file into the knowledge base and enqueue its ingestion."""
    if kind not in UPLOAD_KINDS:
        raise HTTPException(422, f"kind must be one of {sorted(UPLOAD_KINDS)}")
    name = file.filename or ""
    # reject (don't silently rewrite) anything that isn't a plain file name
    if not re.fullmatch(r"[\w-][\w.-]*\.md", name) or ".." in name:
        raise HTTPException(422, "upload a markdown file named like my-runbook.md")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file too large (max 1 MB)")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(422, "file must be UTF-8 text") from None

    target = Path(get_settings().data_dir) / UPLOAD_KINDS[kind] / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    job = await (await get_queue()).enqueue_job("ingest", [str(target)])
    assert job is not None
    return JobOut(job_id=job.job_id, status="queued")


@router.post("/ingest/reindex", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def reindex(_: Admin) -> JobOut:
    """Re-scan the whole knowledge base. Unchanged files are skipped (content hash)."""
    root = Path(get_settings().data_dir)
    job = await (await get_queue()).enqueue_job(
        "ingest", [str(root / "runbooks"), str(root / "postmortems")]
    )
    assert job is not None
    return JobOut(job_id=job.job_id, status="queued")


@router.get("/ingest/jobs/{job_id}", response_model=JobOut)
async def job_status(job_id: str, _: Viewer) -> JobOut:
    job = Job(job_id, await get_queue())
    state = await job.status()
    if state == JobStatus.not_found:
        raise HTTPException(404, "unknown job")
    result = None
    if state == JobStatus.complete:
        info = await job.result_info()
        result = info.result if info else None
    return JobOut(job_id=job_id, status=state.value, result=result)


@router.get("/search", response_model=SearchResponse)
async def search(
    _: Viewer,
    session: Session,
    q: Annotated[str, Query(min_length=2, max_length=2000)],
    mode: Literal["dense", "sparse", "hybrid"] = "hybrid",
    k: Annotated[int, Query(ge=1, le=50)] = 8,
    rerank: bool = False,
    max_per_doc: Annotated[int, Query(ge=0, le=50)] = 2,
    source_type: str | None = None,
    service: str | None = None,
    as_of: datetime | None = None,
) -> SearchResponse:
    cfg = RetrievalConfig(mode=mode, k=k, rerank=rerank, max_per_doc=max_per_doc)
    filters = Filters(
        source_types=[source_type] if source_type else None, service=service, as_of=as_of
    )
    result = await retrieve(session, q, cfg, filters)
    return SearchResponse(
        query=q, config=cfg, timings_ms=result.timings_ms, hits=[_hit(h) for h in result.hits]
    )


@router.post("/search/alert", response_model=AlertSearchResponse)
async def search_for_alert(body: AlertSearchIn, session: Session, _: Viewer) -> AlertSearchResponse:
    """Build the retrieval query the copilot would use for this alert, then search.
    `starts_at` becomes the point-in-time filter, so replays can't see later postmortems."""
    signatures = mine_signatures(body.logs)
    alert = AlertContext(
        alertname=body.alertname,
        service=body.service or body.labels.get("service"),
        summary=body.annotations.get("summary"),
        description=body.annotations.get("description"),
        labels=body.labels,
    )
    query = build_query(alert, signatures)
    result = await retrieve(session, query, body.config, Filters(as_of=body.starts_at))
    return AlertSearchResponse(
        query=query,
        config=body.config,
        timings_ms=result.timings_ms,
        hits=[_hit(h) for h in result.hits],
        signatures=[sg.render() for sg in signatures],
    )
