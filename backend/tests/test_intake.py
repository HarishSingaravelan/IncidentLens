from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Alert, Incident
from app.redis_client import redis

T0 = datetime(2026, 11, 13, 10, 0, tzinfo=UTC)


def am_alert(
    name: str, service: str, at: datetime, status: str = "firing", fp: str | None = None
) -> dict[str, Any]:
    return {
        "status": status,
        "labels": {"alertname": name, "service": service, "severity": "critical"},
        "annotations": {"summary": f"{service}: {name}"},
        "startsAt": at.isoformat(),
        "fingerprint": fp or f"{name}-{service}",
    }


async def post(client: AsyncClient, *alerts: dict[str, Any]) -> None:
    r = await client.post(
        "/api/webhooks/alertmanager",
        json={"status": "firing", "receiver": "x", "alerts": list(alerts)},
    )
    assert r.status_code == 202


async def incidents() -> list[Incident]:
    async with SessionLocal() as s:
        return list((await s.scalars(select(Incident).order_by(Incident.started_at))).all())


async def test_outage_across_dependent_services_is_one_incident(
    db: None, client: AsyncClient
) -> None:
    await redis.flushdb()
    await post(client, am_alert("DBPoolSaturated", "payments", T0))
    await post(client, am_alert("HighErrorRate", "orders", T0 + timedelta(seconds=10)))
    await post(
        client,
        am_alert("HighErrorRate", "gateway", T0 + timedelta(seconds=15)),
        am_alert("HighLatencyP95", "payments", T0 + timedelta(seconds=5)),
    )
    incs = await incidents()
    assert len(incs) == 1
    inc = incs[0]
    assert inc.title == "DBPoolSaturated on payments"
    assert set(inc.services) == {"payments", "orders", "gateway"}
    assert inc.alert_count == 4 and inc.started_at == T0
    # exactly one deferred analysis job, however many alerts arrived
    assert await redis.exists(f"arq:job:analyze:{inc.id}") == 1


async def test_sibling_services_are_separate_incidents(db: None, client: AsyncClient) -> None:
    await post(client, am_alert("DBPoolSaturated", "payments", T0))
    await post(client, am_alert("HighLatencyP95", "inventory", T0 + timedelta(seconds=30)))
    assert sorted(i.services[0] for i in await incidents()) == ["inventory", "payments"]


async def test_alert_outside_window_starts_new_incident(db: None, client: AsyncClient) -> None:
    await post(client, am_alert("HighErrorRate", "orders", T0))
    await post(client, am_alert("HighErrorRate", "orders", T0 + timedelta(hours=1), fp="later"))
    assert len(await incidents()) == 2


async def test_redelivery_does_not_double_count(db: None, client: AsyncClient) -> None:
    a = am_alert("HighErrorRate", "orders", T0)
    for _ in range(3):
        await post(client, a)
    incs = await incidents()
    assert len(incs) == 1 and incs[0].alert_count == 1


async def test_incident_resolves_when_all_alerts_resolve(db: None, client: AsyncClient) -> None:
    await post(
        client, am_alert("DBPoolSaturated", "payments", T0), am_alert("HighErrorRate", "orders", T0)
    )
    await post(client, am_alert("DBPoolSaturated", "payments", T0, status="resolved"))
    assert (await incidents())[0].resolved_at is None  # orders still firing
    await post(client, am_alert("HighErrorRate", "orders", T0, status="resolved"))
    assert (await incidents())[0].resolved_at is not None
    async with SessionLocal() as s:
        assert {a.status for a in (await s.scalars(select(Alert))).all()} == {"resolved"}


async def test_later_failure_in_a_dependency_is_a_new_incident(
    db: None, client: AsyncClient
) -> None:
    """Regression (found live, S2 then S8): orders bad deploy, recovery noise keeps the incident
    open, then the payment provider fails 3.5 min later. That's a new failure, not orders'."""
    await post(
        client,
        am_alert("UpstreamConnectionErrors", "orders", T0),
        am_alert("HighErrorRate", "gateway", T0),
    )
    await post(
        client, am_alert("HighLatencyP95", "inventory", T0 + timedelta(seconds=90))
    )  # dependency, close in time: joins
    t8 = T0 + timedelta(minutes=3, seconds=30)
    await post(
        client, am_alert("UpstreamTimeouts", "payments", t8)
    )  # dependency, much later: new incident
    await post(
        client,
        am_alert("HighErrorRate", "orders", t8 + timedelta(seconds=5), fp="o2"),
        am_alert("HighLatencyP95", "gateway", t8 + timedelta(seconds=5), fp="g2"),
    )  # callers: follow the newest
    incs = await incidents()
    assert [sorted(i.services) for i in incs] == [
        ["gateway", "inventory", "orders"],
        ["gateway", "orders", "payments"],
    ]
    assert [i.alert_count for i in incs] == [3, 3]
