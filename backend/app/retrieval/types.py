import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, or_

from app.models import Chunk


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
    # per-stage ranks/scores, for debugging and the search playground
    trace: dict[str, float] = field(default_factory=dict)


@dataclass
class Filters:
    source_types: list[str] | None = None
    service: str | None = None
    # point-in-time: hide documents dated after this moment (no leakage when replaying
    # an old incident: its own postmortem must not be retrievable)
    as_of: datetime | None = None

    def clauses(self) -> list[ColumnElement[bool]]:
        out: list[ColumnElement[bool]] = []
        if self.source_types:
            out.append(Chunk.source_type.in_(self.source_types))
        if self.service:
            out.append(
                or_(Chunk.service == self.service, Chunk.meta["services"].contains([self.service]))
            )
        if self.as_of:
            out.append(or_(Chunk.event_time.is_(None), Chunk.event_time < self.as_of))
        return out


class RetrievalConfig(BaseModel):
    """Every knob plan.md's experiments turn. Defaults = current production choice."""

    mode: Literal["dense", "sparse", "hybrid"] = "hybrid"
    k: int = Field(8, ge=1, le=50)
    candidates: int = Field(50, ge=1, le=500)  # per retriever, before fusion
    rrf_k: int = 60
    dense_weight: float = 1.0
    sparse_weight: float = 1.0
    max_per_doc: int = 2  # 0 = unlimited
    ef_search: int = 40  # HNSW candidate list
    rerank: bool = False
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    rerank_top_n: int = 30
