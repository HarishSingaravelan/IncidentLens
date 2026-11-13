from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Viewer
from app.db import get_session
from app.models import EvalRun

router = APIRouter(prefix="/evals", tags=["evals"])
Session = Annotated[AsyncSession, Depends(get_session)]


class EvalRunOut(BaseModel):
    id: str
    name: str
    git_sha: str | None
    config: dict[str, Any]
    metrics: dict[str, Any]
    created_at: datetime


@router.get("", response_model=list[EvalRunOut])
async def list_eval_runs(
    _: Viewer, session: Session, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[EvalRunOut]:
    rows = await session.scalars(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(limit))
    return [
        EvalRunOut(
            id=str(r.id),
            name=r.name,
            git_sha=r.git_sha,
            config=r.config,
            metrics=r.metrics,
            created_at=r.created_at,
        )
        for r in rows
    ]
