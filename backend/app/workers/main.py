"""arq worker entrypoint. Real tasks (ingestion, incident analysis) arrive in later phases."""

from typing import Any, ClassVar

from arq.connections import RedisSettings

from app.config import get_settings
from app.logging import configure_logging


async def ping(_: dict[str, Any]) -> str:
    """Smoke-test task: proves api -> redis -> worker round trip works."""
    return "pong"


async def startup(_: dict[str, Any]) -> None:
    configure_logging(get_settings().log_level)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 20
    job_timeout = 300
    health_check_interval = 10
