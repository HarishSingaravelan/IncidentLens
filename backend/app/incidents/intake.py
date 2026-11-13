"""Alert intake: idempotent upsert + correlation of alerts into incidents.

One outage fires many alerts (payments pool, orders errors, gateway latency). They are
grouped into ONE incident when:
  - the incident is still open and saw an alert within INCIDENT_WINDOW, and
  - the new alert is causally related in the dependency graph (see `belongs_to`): same
    service, a caller showing symptoms, or a dependency that failed at about the same time.
Unrelated services (siblings like inventory/payments) never merge.

Grouping runs under a Postgres transaction-level advisory lock: two api replicas receiving
related alerts at the same instant can't both create an incident.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Alert, Incident
from app.retrieval.topology import Topology, get_topology
from app.schemas import AlertmanagerAlert

log = structlog.get_logger()

GROUPING_LOCK_KEY = 7_340_001  # arbitrary constant: one global grouping lock


@dataclass
class IntakeResult:
    received: int
    new_incidents: list[uuid.UUID] = field(default_factory=list)
    attached: int = 0
    resolved_incidents: list[uuid.UUID] = field(default_factory=list)


async def ingest_alerts(session: AsyncSession, alerts: list[AlertmanagerAlert]) -> IntakeResult:
    result = IntakeResult(received=len(alerts))
    if not alerts:
        return result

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
        for a in alerts
    ]
    stmt = insert(Alert).values(rows)
    upsert = stmt.on_conflict_do_update(
        constraint="uq_alerts_fingerprint_starts_at",
        set_={"status": stmt.excluded.status, "annotations": stmt.excluded.annotations},
    ).returning(Alert.id)
    ids = list((await session.scalars(upsert)).all())

    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": GROUPING_LOCK_KEY})
    pending = (
        await session.scalars(
            select(Alert)
            .where(Alert.id.in_(ids), Alert.incident_id.is_(None), Alert.status == "firing")
            .order_by(Alert.starts_at)
        )
    ).all()
    topo = get_topology()
    window = timedelta(minutes=get_settings().incident_window_min)
    for alert in pending:
        incident = await _find_incident(session, alert, topo, window)
        if incident is None:
            incident = Incident(
                title=f"{alert.alertname} on {alert.service or 'unknown'}",
                service=alert.service,
                started_at=alert.starts_at,
                status="analyzing",
                services=[],
                alert_count=0,
            )
            session.add(incident)
            await session.flush()
            result.new_incidents.append(incident.id)
        else:
            result.attached += 1
        _attach(incident, alert)

    result.resolved_incidents = await _close_resolved(session, ids)
    return result


async def _find_incident(
    session: AsyncSession, alert: Alert, topo: Topology, window: timedelta
) -> Incident | None:
    open_incidents = (
        await session.scalars(
            select(Incident)
            .where(
                Incident.resolved_at.is_(None),
                Incident.last_alert_at >= alert.starts_at - window,
            )
            .order_by(Incident.last_alert_at.desc())
        )
    ).all()
    cascade = timedelta(seconds=get_settings().incident_cascade_window_s)
    for inc in open_incidents:
        if belongs_to(alert.service, alert.starts_at, inc, topo, cascade):
            return inc
    return None


def belongs_to(
    service: str | None, starts_at: datetime, inc: Incident, topo: Topology, cascade: timedelta
) -> bool:
    """Causal-direction-aware correlation.

    - same service as the incident            -> same incident
    - a CALLER of an incident service          -> symptom spreading upward: same incident
    - a DEPENDENCY of an incident service      -> only if it fired close to the incident start.
      When a dependency is the root cause its alerts fire first or together; a deeper
      service starting to fail minutes later is a new failure, not this one.
    """
    if service is None or service in inc.services:
        return True
    if any(topo.depends_on(service, s) for s in inc.services):
        return True
    if any(topo.depends_on(s, service) for s in inc.services):
        return starts_at - inc.started_at <= cascade
    return False


def _attach(incident: Incident, alert: Alert) -> None:
    alert.incident_id = incident.id
    if alert.service and alert.service not in incident.services:
        incident.services = [*incident.services, alert.service]  # new list: JSONB change tracking
    incident.alert_count = (incident.alert_count or 0) + 1
    incident.started_at = min(incident.started_at, alert.starts_at)
    incident.last_alert_at = max(incident.last_alert_at or alert.starts_at, alert.starts_at)


async def _close_resolved(session: AsyncSession, alert_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """An incident is resolved when none of its alerts is still firing."""
    touched = set(
        (await session.scalars(select(Alert.incident_id).where(Alert.id.in_(alert_ids)))).all()
    )
    touched.discard(None)
    closed = []
    for inc_id in touched:
        firing = await session.scalar(
            select(func.count())
            .select_from(Alert)
            .where(Alert.incident_id == inc_id, Alert.status == "firing")
        )
        if firing == 0:
            inc = await session.get(Incident, inc_id)
            if inc and inc.resolved_at is None:
                inc.resolved_at = datetime.now(UTC)
                closed.append(inc.id)
    return closed
