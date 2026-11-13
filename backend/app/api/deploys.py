from datetime import datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import MachineKey, Viewer
from app.db import get_session
from app.models import Deploy
from app.schemas import DeployIn, DeployOut

router = APIRouter(tags=["deploys"])
log = structlog.get_logger()

Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/deploys", status_code=status.HTTP_201_CREATED, response_model=DeployOut)
async def record_deploy(body: DeployIn, session: Session, _: MachineKey) -> Deploy:
    """Called by the deploy pipeline (victim/deploy.py) every time a service ships."""
    deploy = Deploy(**body.model_dump())
    session.add(deploy)
    await session.commit()
    log.info("deploy_recorded", service=deploy.service, git_sha=deploy.git_sha)
    return deploy


@router.get("/deploys", response_model=list[DeployOut])
async def list_deploys(
    _: Viewer,
    session: Session,
    service: str | None = None,
    since: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[Deploy]:
    stmt = select(Deploy).order_by(Deploy.deployed_at.desc()).limit(limit)
    if service:
        stmt = stmt.where(Deploy.service == service)
    if since:
        stmt = stmt.where(Deploy.deployed_at >= since)
    return list((await session.scalars(stmt)).all())
