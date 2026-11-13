from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_healthz() -> None:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        r = await c.get("/api/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
