"""Every migration must apply on an empty DB and fully reverse (upgrade -> base -> upgrade).

Runs against a throwaway database so it never touches dev or test data.
"""

import asyncio
from argparse import Namespace
from pathlib import Path

import asyncpg
import pytest
from alembic.config import Config

from alembic import command
from app.config import get_settings

DB = "incidentlens_migrations"


async def _recreate_db() -> bool:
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
        await conn.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{DB}"')
    finally:
        await conn.close()
    return True


def _alembic(url: str) -> Config:
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"), cmd_opts=Namespace(x=[f"url={url}"]))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return cfg


def test_migrations_round_trip() -> None:
    if not asyncio.run(_recreate_db()):
        pytest.skip("Postgres not reachable")
    s = get_settings()
    url = (
        f"postgresql+asyncpg://{s.postgres_user}:{s.postgres_password}"
        f"@{s.postgres_host}:{s.postgres_port}/{DB}"
    )
    cfg = _alembic(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
