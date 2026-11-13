"""Test setup: a dedicated `incidentlens_test` database on the compose Postgres (host port 5433).

Env vars must be set before any `app.*` import because settings and the engine are module-level.
"""

import os

os.environ["ENVIRONMENT"] = "test"
os.environ["POSTGRES_DB"] = "incidentlens_test"
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PORT", "5433")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ["AUTH_ENABLED"] = "false"  # enabled explicitly in test_auth.py
os.environ["ANALYSIS_RERANK"] = "false"  # no cross-encoder download in unit tests
os.environ["ANALYSIS_DEFER_S"] = "0"
os.environ["SEMANTIC_CACHE_ENABLED"] = "false"  # enabled explicitly in its own test
# repo data dir (topology.yaml etc.) instead of the container path /data
os.environ.setdefault(
    "DATA_DIR", os.path.join(os.path.dirname(__file__), os.pardir, os.pardir, "data")
)

from collections.abc import AsyncIterator

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.main import create_app
from app.models import Base


async def _ensure_database() -> bool:
    s = get_settings()
    try:
        conn = await asyncpg.connect(
            user=s.postgres_user,
            password=s.postgres_password,
            host=s.postgres_host,
            port=s.postgres_port,
            database="postgres",
            timeout=3,
        )
    except (OSError, asyncpg.PostgresError):
        return False
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", s.postgres_db)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{s.postgres_db}"')
    finally:
        await conn.close()
    return True


@pytest.fixture(scope="session")
async def db_schema() -> AsyncIterator[None]:
    if not await _ensure_database():
        pytest.skip(
            "Postgres not reachable on localhost:5433 (run `docker compose up -d postgres`)"
        )
    async with engine.begin() as conn:
        # reset the whole schema: drop_all only knows current models, not stale tables
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest.fixture
async def db(db_schema: None) -> AsyncIterator[None]:
    """Empty every table before each test."""
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c
