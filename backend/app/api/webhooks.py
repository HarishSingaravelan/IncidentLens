from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import MachineKey, Viewer
from app.config import get_settings
from app.db import get_session
from app.incidents.intake import ingest_alerts
from app.models import Alert
from app.queue import get_queue
from app.schemas import AlertmanagerWebhook, AlertOut, WebhookAccepted

router = APIRouter(tags=["alerts"])
log = structlog.get_logger()

Session = Annotated[AsyncSession, Depends(get_session)]


async def enqueue_analysis(incident_id: str, defer_s: int) -> None:
    """Deterministic job id: re-enqueueing the same incident while a job is pending is a
    no-op in arq, so an alert storm can never produce duplicate analyses."""
    await (await get_queue()).enqueue_job(
        "analyze_incident", incident_id, _job_id=f"analyze:{incident_id}", _defer_by=defer_s
    )


@router.post(
    "/webhooks/alertmanager",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookAccepted,
)
async def alertmanager_webhook(
    payload: AlertmanagerWebhook, session: Session, _: MachineKey
) -> WebhookAccepted:
    """Fast and idempotent: Alertmanager retries on failure and repeats firing alerts.
    Correlation happens here; analysis is queued (deferred so sibling alerts can join)."""
    result = await ingest_alerts(session, payload.alerts)
    await session.commit()  # commit BEFORE enqueueing: the worker must see the incident
    for incident_id in result.new_incidents:
        await enqueue_analysis(str(incident_id), get_settings().analysis_defer_s)
    log.info(
        "alerts_received",
        count=result.received,
        status=payload.status,
        new_incidents=len(result.new_incidents),
        attached=result.attached,
        resolved_incidents=len(result.resolved_incidents),
    )
    return WebhookAccepted(received=result.received)


@router.get("/alerts", response_model=list[AlertOut])
async def list_alerts(
    _: Viewer,
    session: Session,
    status_: Annotated[str | None, Query(alias="status")] = None,
    service: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Alert]:
    stmt = select(Alert).order_by(Alert.starts_at.desc()).limit(limit)
    if status_:
        stmt = stmt.where(Alert.status == status_)
    if service:
        stmt = stmt.where(Alert.service == service)
    return list((await session.scalars(stmt)).all())
