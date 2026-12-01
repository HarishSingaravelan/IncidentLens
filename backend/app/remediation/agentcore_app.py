"""The remediation graph hosted on Amazon Bedrock AgentCore Runtime.

    local worker ──invoke {"action":"start", state}──▶ AgentCore Runtime (this file)
                 ◀── {"updates": [...]} ────────────   graph runs until the approval interrupt
                                                         │ checkpoint
                                                         ▼
                                                   AgentCore Memory (thread = remediation id)
    human decides (minutes or days later)
    local worker ──invoke {"action":"resume", decision}──▶ any new session: state reloaded
                 ◀── {"updates": [...]} ───────────────    from Memory, graph continues

The graph is the same code as the local path (app/remediation/graph.py); only its three
injected dependencies change: the LLM gateway (Bedrock via the runtime's IAM role), the
checkpointer (AgentCore Memory instead of Postgres) and the updater (status changes are
collected and returned instead of written to Postgres, which this runtime can't reach). The
local worker applies the returned updates, so the UI and API don't know where the agent ran.

Run locally for a smoke test:  python -m app.remediation.agentcore_app   (port 8080)
"""

import contextvars
import os
from typing import Any

import httpx
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langgraph.types import Command

from app.config import get_settings
from app.llm.gateway import LLMGateway, build_providers
from app.llm.providers import Provider
from app.llm.types import LLMRequest
from app.remediation.graph import build_graph

ACTOR_ID = "incidentlens"  # AgentCore Memory partitions events by actor; one app = one actor

# status updates made by the graph during the current invocation (one list per request)
_updates: contextvars.ContextVar[list[dict[str, Any]]] = contextvars.ContextVar("updates")


async def collect_update(remediation_id: str, **fields: Any) -> None:
    _updates.get().append(fields)


class RuntimeGateway(LLMGateway):
    """No Postgres here: per-call bookkeeping goes to the runtime's logs instead."""

    async def _record(
        self,
        provider: Provider,
        req: LLMRequest,
        status: str,
        ms: int,
        prompt_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        print(  # stdout -> CloudWatch Logs (no prompt text, only metadata)
            f"llm_call provider={provider.name} model={provider.model} purpose={req.purpose} "
            f"status={status} ms={ms} in={prompt_tokens} out={output_tokens}",
            flush=True,
        )


_graph: Any = None


def get_graph() -> Any:
    global _graph
    if _graph is None:
        from langgraph_checkpoint_aws import AgentCoreMemorySaver

        s = get_settings()
        fix = s.model_copy(update=s.remediation_overrides())
        gateway = RuntimeGateway(build_providers(fix, httpx.AsyncClient()), fix)
        saver = AgentCoreMemorySaver(os.environ["AGENTCORE_MEMORY_ID"], region_name=s.aws_region)
        _graph = build_graph(gateway, collect_update, saver)
    return _graph


def graph_config(remediation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": remediation_id, "actor_id": ACTOR_ID}}


async def handle(payload: dict[str, Any], graph: Any) -> dict[str, Any]:
    """start: {"action":"start","state":{...FixState}}
    resume: {"action":"resume","remediation_id":..., "decision":{"action":..,"comment":..}}"""
    action = payload.get("action")
    rid = payload.get("remediation_id") or (payload.get("state") or {}).get("remediation_id")
    if action not in ("start", "resume") or not isinstance(rid, str):
        return {"error": "expected action start|resume and a remediation_id", "updates": []}
    token = _updates.set([])
    try:
        if action == "start":
            await graph.ainvoke(payload["state"], graph_config(rid))
        else:
            await graph.ainvoke(Command(resume=payload["decision"]), graph_config(rid))
        return {"remediation_id": rid, "updates": _updates.get()}
    finally:
        _updates.reset(token)


app = BedrockAgentCoreApp()


@app.entrypoint
async def invoke(payload: dict[str, Any]) -> dict[str, Any]:
    return await handle(payload, get_graph())


if __name__ == "__main__":
    app.run()
