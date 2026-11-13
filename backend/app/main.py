from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api import deploys, health, webhooks
from app.config import get_settings
from app.db import engine
from app.logging import configure_logging
from app.redis_client import redis

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    log.info("startup", environment=settings.environment)
    yield
    # graceful shutdown: release pooled connections
    await engine.dispose()
    await redis.aclose()
    log.info("shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title="IncidentLens API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    for router in (health.router, webhooks.router, deploys.router):
        app.include_router(router, prefix="/api")
    return app


app = create_app()
