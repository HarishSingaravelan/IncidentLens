from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Alert
from app.schemas import AlertmanagerWebhook, AlertOut, WebhookAccepted

router = APIRouter(tags=["alerts"])
log = structlog.get_logger()

Session = Annotated[AsyncSession, Depends(get_session)]


@router.post(
    "/webhooks/alertmanager",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookAccepted,
)
async def alertmanager_webhook(payload: AlertmanagerWebhook, session: Session) -> WebhookAccepted:
    """Ingest alerts. Must be fast and idempotent: Alertmanager retries on failure and
    re-sends firing alerts every repeat_interval. Analysis is NOT done here (Phase 5 enqueues it).
    """
    if not payload.alerts:
        return WebhookAccepted(received=0)

    rows = [
        {
            "fingerprint": a.fingerprint,
            "alertname": a.labels.get("alertname", "unknown"),
            "service": a.labels.get("service"),
            "severity": a.labels.get("severity"),
            "labels": a.labels,
            "annotations": a.annotations,
            "starts_at": a.startsAt,
            "status": a.status,
        }
        for a in payload.alerts
    ]
    stmt = insert(Alert).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_alerts_fingerprint_starts_at",
        set_={"status": stmt.excluded.status, "annotations": stmt.excluded.annotations},
    )
    await session.execute(stmt)
    await session.commit()
    log.info(
        "alerts_received",
        count=len(rows),
        status=payload.status,
        alertnames=sorted({a.labels.get("alertname", "unknown") for a in payload.alerts}),
    )
    return WebhookAccepted(received=len(rows))


@router.get("/alerts", response_model=list[AlertOut])
async def list_alerts(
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
