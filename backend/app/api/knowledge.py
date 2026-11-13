"""Knowledge base API: list documents, upload, reindex (async via worker), search."""

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from arq.jobs import Job, JobStatus
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.models import Chunk, Document
from app.queue import get_queue
from app.retrieval.dense import dense_search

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


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(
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
async def upload_document(file: UploadFile, kind: str = "runbook") -> JobOut:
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
async def reindex() -> JobOut:
    """Re-scan the whole knowledge base. Unchanged files are skipped (content hash)."""
    root = Path(get_settings().data_dir)
    job = await (await get_queue()).enqueue_job(
        "ingest", [str(root / "runbooks"), str(root / "postmortems")]
    )
    assert job is not None
    return JobOut(job_id=job.job_id, status="queued")


@router.get("/ingest/jobs/{job_id}", response_model=JobOut)
async def job_status(job_id: str) -> JobOut:
    job = Job(job_id, await get_queue())
    state = await job.status()
    if state == JobStatus.not_found:
        raise HTTPException(404, "unknown job")
    result = None
    if state == JobStatus.complete:
        info = await job.result_info()
        result = info.result if info else None
    return JobOut(job_id=job_id, status=state.value, result=result)


@router.get("/search", response_model=list[SearchHit])
async def search(
    session: Session,
    q: Annotated[str, Query(min_length=2, max_length=500)],
    k: Annotated[int, Query(ge=1, le=50)] = 10,
    source_type: str | None = None,
    service: str | None = None,
) -> list[SearchHit]:
    hits = await dense_search(session, q, k=k, source_type=source_type, service=service)
    return [
        SearchHit(
            chunk_id=str(h.chunk_id),
            title=h.title,
            uri=h.uri,
            source_type=h.source_type,
            score=h.score,
            text=h.text,
            section=h.meta.get("section"),
        )
        for h in hits
    ]
