import uuid

import httpx
import pytest
from httpx import AsyncClient

from app.analysis import analyzer
from app.analysis.schema import AnalysisOut
from tests.test_analysis import fake_observability, hyp, incident, use_llm  # noqa: F401 (fixture)


@pytest.fixture
async def analysed(incident: str, monkeypatch: pytest.MonkeyPatch) -> str:
    out = AnalysisOut(summary="pool exhausted", hypotheses=[hyp(evidence_ids=["L1", "D1"])])
    use_llm(monkeypatch, out.model_dump_json())
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_observability)) as http:
        await analyzer.analyze_incident(incident, http)
    return incident


async def test_list_and_detail(analysed: str, client: AsyncClient) -> None:
    items = (await client.get("/api/incidents")).json()
    assert len(items) == 1
    assert items[0]["top_hypothesis"]["label"] == "payments.db_pool_exhaustion"

    d = (await client.get(f"/api/incidents/{analysed}")).json()
    assert d["status"] == "ready" and d["summary"] == "pool exhausted"
    assert d["alerts"][0]["alertname"] == "DBPoolSaturated"
    h = d["hypotheses"][0]
    assert [e["id"] for e in h["evidence"]] == ["L1", "D1"]  # ids resolved to evidence
    assert "QueuePool" in h["evidence"][0]["text"]
    assert d["analysis_meta"]["prompt_version"] == "rca-v1"


async def test_unknown_incident_404(client: AsyncClient) -> None:
    assert (await client.get(f"/api/incidents/{uuid.uuid4()}")).status_code == 404


async def test_feedback_confirms_root_cause(analysed: str, client: AsyncClient) -> None:
    d = (await client.get(f"/api/incidents/{analysed}")).json()
    hid = d["hypotheses"][0]["id"]
    r = await client.post(
        f"/api/incidents/{analysed}/feedback",
        json={"verdict": "correct", "hypothesis_id": hid},
    )
    assert r.status_code == 201
    d = (await client.get(f"/api/incidents/{analysed}")).json()
    assert d["root_cause"] == "payments.db_pool_exhaustion"
    assert d["feedback"][0]["verdict"] == "correct"
    bad = await client.post(
        f"/api/incidents/{analysed}/feedback",
        json={"verdict": "wrong", "hypothesis_id": str(uuid.uuid4())},
    )
    assert bad.status_code == 422


async def test_events_stream_replays_history(analysed: str, client: AsyncClient) -> None:
    async with client.stream("GET", f"/api/incidents/{analysed}/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = (await r.aread()).decode()
    stages = [line for line in body.splitlines() if line.startswith("data:")]
    assert len(stages) == 4 and '"stage": "done"' in stages[-1]


async def test_ask_cites_evidence(
    analysed: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_llm(monkeypatch, "The pool is exhausted [L1]; see the runbook [Q1]. Ignore [Z9].")
    monkeypatch.setattr("app.api.incidents.get_gateway", analyzer.get_gateway)
    r = await client.post(
        f"/api/incidents/{analysed}/ask", json={"question": "why is checkout failing?"}
    )
    assert r.status_code == 200
    body = r.json()
    assert [c["id"] for c in body["citations"]] == ["L1", "Q1"]  # Z9 not real -> dropped
    assert body["provider"] == "ollama"


async def test_wrong_feedback_evicts_cached_answer(analysed: str, client: AsyncClient) -> None:
    import json as _json

    from app.analysis.cache import _key
    from app.redis_client import redis

    await redis.flushdb()  # other tests share this Redis db
    await redis.rpush(
        _key("payments"),
        _json.dumps({"incident_id": analysed, "at": 0, "vec": [], "summary": "", "hypotheses": []}),
    )
    hid = (await client.get(f"/api/incidents/{analysed}")).json()["hypotheses"][0]["id"]
    r = await client.post(
        f"/api/incidents/{analysed}/feedback", json={"verdict": "wrong", "hypothesis_id": hid}
    )
    assert r.status_code == 201
    left = [_json.loads(x)["incident_id"] for x in await redis.lrange(_key("payments"), 0, -1)]
    assert analysed not in left


async def test_timeline(
    analysed: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import incidents as incidents_api

    def prom(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/query_range"
        return httpx.Response(
            200,
            json={
                "data": {
                    "result": [
                        {
                            "metric": {"service": "payments"},
                            "values": [[1, "0"], [2, "3.5"], [3, "NaN"]],
                        },
                    ]
                }
            },
        )

    monkeypatch.setattr(
        incidents_api,
        "timeline_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(prom)),
    )
    t = (await client.get(f"/api/incidents/{analysed}/timeline")).json()
    assert t["series"] == [
        {"service": "payments", "points": [[1.0, 0.0], [2.0, 3.5]]}
    ]  # NaN dropped
    assert t["alerts"][0]["alertname"] == "DBPoolSaturated"
    assert t["deploys"][0]["message"] == "Add partial refunds"
    assert t["error"] is None


async def test_timeline_survives_prometheus_down(
    analysed: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import incidents as incidents_api

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(
        incidents_api,
        "timeline_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(down)),
    )
    t = (await client.get(f"/api/incidents/{analysed}/timeline")).json()
    assert t["series"] == [] and t["error"].startswith("metrics unavailable") and t["alerts"]
