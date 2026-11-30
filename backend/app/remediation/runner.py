"""Glue between the remediation graph, the database, the source checkout and the worker."""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import update

from app.config import get_settings
from app.db import SessionLocal
from app.models import Hypothesis, Incident, Remediation
from app.remediation.graph import FixState
from app.retrieval.topology import get_topology


async def db_update(remediation_id: str, **fields: Any) -> None:
    async with SessionLocal() as s, s.begin():
        await s.execute(
            update(Remediation)
            .where(Remediation.id == uuid.UUID(remediation_id))
            .values(**fields, updated_at=datetime.now(UTC))
        )


def load_sources(service: str) -> dict[str, str]:
    root = Path(get_settings().remediation_source_root)
    out = {}
    for rel in get_topology().source_files(service):
        p = (root / rel).resolve()
        if root.resolve() in p.parents and p.is_file():  # never read outside the source root
            out[rel] = p.read_text(encoding="utf-8")
    return out


async def initial_state(remediation_id: str) -> FixState | str:
    """Everything the model needs, or an error message if a fix can't be attempted."""
    async with SessionLocal() as s:
        rem = await s.get(Remediation, uuid.UUID(remediation_id))
        if rem is None:
            return "remediation not found"
        inc = await s.get(Incident, rem.incident_id)
        hyp = await s.get(Hypothesis, rem.hypothesis_id) if rem.hypothesis_id else None
        if inc is None or hyp is None:
            return "incident or hypothesis no longer exists"
        evidence = {e["id"]: e["text"] for e in (inc.analysis or {}).get("evidence", [])}
        cited = [f"[{e['id']}] {evidence[e['id']]}" for e in hyp.evidence if e["id"] in evidence]
        service = rem.service or ""
        diagnosis = "\n".join(
            [
                f"Incident: {inc.title}",
                f"Confirmed root cause ({hyp.cause_label or hyp.category}): {hyp.cause}",
                f"Reasoning: {hyp.reasoning or '-'}",
                "<evidence>",
                *cited,
                "</evidence>",
                "Suggested next steps: " + "; ".join(hyp.next_steps or []),
            ]
        )
    sources = load_sources(service)
    if not sources:
        return f"no source files configured for service {service!r} (topology.yaml `source`)"
    return {
        "remediation_id": remediation_id,
        "diagnosis": diagnosis,
        "sources": sources,
        "attempts": 0,
        "revisions": 0,
    }


def _config(remediation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": remediation_id}}


async def start(graph: Any, remediation_id: str) -> str:
    state = await initial_state(remediation_id)
    if isinstance(state, str):
        await db_update(remediation_id, status="failed", error=state)
        return state
    await graph.ainvoke(state, _config(remediation_id))  # runs until the approval interrupt
    return "ok"


async def resume(graph: Any, remediation_id: str, action: str, comment: str | None) -> str:
    await graph.ainvoke(
        Command(resume={"action": action, "comment": comment}), _config(remediation_id)
    )
    return action


async def open_checkpointer() -> tuple[AsyncPostgresSaver, AsyncConnectionPool[Any]]:
    """Durable LangGraph checkpoints in the app's Postgres (tables created on first run)."""
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=get_settings().postgres_dsn,
        max_size=4,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    return saver, pool
