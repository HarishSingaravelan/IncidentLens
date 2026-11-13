from httpx import AsyncClient


async def test_record_and_filter_deploys(db: None, client: AsyncClient) -> None:
    for service, sha, ts in [
        ("orders", "a1b2c3d", "2026-11-13T09:00:00Z"),
        ("payments", "d4e5f6a", "2026-11-13T09:30:00Z"),
        ("orders", "0f9e8d7", "2026-11-13T10:00:00Z"),
    ]:
        r = await client.post(
            "/api/deploys",
            json={
                "service": service,
                "git_sha": sha,
                "author": "dev@example.com",
                "message": "ship it",
                "deployed_at": ts,
            },
        )
        assert r.status_code == 201

    orders = (await client.get("/api/deploys", params={"service": "orders"})).json()
    assert [d["git_sha"] for d in orders] == ["0f9e8d7", "a1b2c3d"]  # newest first

    recent = (await client.get("/api/deploys", params={"since": "2026-11-13T09:15:00Z"})).json()
    assert {d["git_sha"] for d in recent} == {"d4e5f6a", "0f9e8d7"}


async def test_deploy_validation(client: AsyncClient) -> None:
    r = await client.post("/api/deploys", json={"service": "", "git_sha": "x", "author": "a"})
    assert r.status_code == 422
