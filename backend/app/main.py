from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app import observability
from app.api import auth, deploys, evals, health, incidents, knowledge, remediations, webhooks
from app.config import get_settings
from app.db import engine
from app.logging import configure_logging
from app.queue import close_queue
from app.redis_client import redis

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    log.info("startup", environment=settings.environment, auth_enabled=settings.auth_enabled)
    if settings.auth_enabled and settings.jwt_secret == "dev-insecure-change-me-0123456789abcdef":
        log.warning("jwt_secret_is_default", hint="set JWT_SECRET outside local development")
    await auth.bootstrap_users()
    yield
    # graceful shutdown: release pooled connections
    await engine.dispose()
    await redis.aclose()
    await close_queue()
    log.info("shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title="IncidentLens API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    for router in (
        health.router,
        webhooks.router,
        deploys.router,
        knowledge.router,
        incidents.router,
        remediations.router,
        auth.router,
        evals.router,
    ):
        app.include_router(router, prefix="/api")

    observability.install(app)

    @app.get("/api/metrics", include_in_schema=False)
    async def metrics() -> Response:
        await observability.refresh_queue_depth()
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
