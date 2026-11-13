from typing import Any

from httpx import AsyncClient


def _payload(status: str = "firing", fingerprint: str = "abc123") -> dict[str, Any]:
    return {
        "version": "4",
        "status": status,
        "receiver": "incidentlens",
        "groupLabels": {"alertname": "HighErrorRate", "service": "payments"},
        "commonLabels": {},
        "alerts": [
            {
                "status": status,
                "labels": {
                    "alertname": "HighErrorRate",
                    "service": "payments",
                    "severity": "critical",
                },
                "annotations": {"summary": "payments 5xx ratio above 5%"},
                "startsAt": "2026-11-13T10:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "fingerprint": fingerprint,
            }
        ],
    }


async def test_webhook_stores_alert(db: None, client: AsyncClient) -> None:
    r = await client.post("/api/webhooks/alertmanager", json=_payload())
    assert r.status_code == 202
    assert r.json() == {"received": 1}

    alerts = (await client.get("/api/alerts")).json()
    assert len(alerts) == 1
    assert alerts[0]["alertname"] == "HighErrorRate"
    assert alerts[0]["service"] == "payments"
    assert alerts[0]["status"] == "firing"


async def test_webhook_is_idempotent_and_tracks_resolution(db: None, client: AsyncClient) -> None:
    # Alertmanager retries and repeats: the same alert must not create duplicates
    for _ in range(3):
        assert (await client.post("/api/webhooks/alertmanager", json=_payload())).status_code == 202
    await client.post("/api/webhooks/alertmanager", json=_payload(status="resolved"))

    alerts = (await client.get("/api/alerts")).json()
    assert len(alerts) == 1
    assert alerts[0]["status"] == "resolved"


async def test_webhook_rejects_malformed_payload(client: AsyncClient) -> None:
    r = await client.post("/api/webhooks/alertmanager", json={"alerts": [{"labels": {}}]})
    assert r.status_code == 422


async def test_upload_rejects_path_traversal(client: AsyncClient) -> None:
    for bad in ("../../evil.md", "..md", "notes.txt", "a/b.md"):
        r = await client.post("/api/documents", files={"file": (bad, b"# x\n", "text/markdown")})
        assert r.status_code == 422, bad
