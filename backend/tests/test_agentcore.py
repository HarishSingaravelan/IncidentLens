"""AgentCore path without AWS: a fake `bedrock-agentcore` client runs the runtime's handler
in-process. Each invocation builds a NEW graph that shares only the checkpointer, like a fresh
AgentCore session that has to reload the paused state from AgentCore Memory."""

import asyncio
import json
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.remediation.agentcore_app import collect_update, handle
from app.remediation.graph import build_graph
from app.remediation.remote import AgentCoreGraph
from app.remediation.runner import resume
from tests.test_llm_gateway import Scripted, gateway
from tests.test_remediation import SRC, proposal, statuses

GOOD = proposal(
    "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=16, acquire_timeout=2.0)"
)


class FakeAgentCore:
    def __init__(self, script: list[str]) -> None:
        self.memory = InMemorySaver()  # stands in for AgentCore Memory: survives sessions
        self.script = script
        self.sessions: list[str] = []

    def invoke_agent_runtime(self, **kw: Any) -> dict[str, Any]:
        self.sessions.append(kw["runtimeSessionId"])
        graph = build_graph(gateway(Scripted("m", self.script)), collect_update, self.memory)
        result = asyncio.run(handle(json.loads(kw["payload"]), graph))
        return {"response": json.dumps(result).encode()}


def remote(fake: FakeAgentCore, updates: list[dict[str, Any]]) -> AgentCoreGraph:
    async def update(_: str, **fields: Any) -> None:
        updates.append(fields)

    return AgentCoreGraph("arn:aws:bedrock-agentcore:us-east-2:0:runtime/x", update, fake)


async def test_start_pauses_then_resume_in_a_new_session_approves() -> None:
    fake, updates = FakeAgentCore([GOOD]), []
    rid = "11111111-2222-3333-4444-555555555555"
    g = remote(fake, updates)
    state = {"remediation_id": rid, "diagnosis": "pool exhausted", "sources": SRC}
    await g.ainvoke(state, {"configurable": {"thread_id": rid}})
    assert statuses(updates)[-1] == "awaiting_approval"
    assert "+pool = DBPool(size=16" in updates[-1]["diff"]

    await resume(g, rid, "approve", None)  # the runner's real resume path
    assert statuses(updates)[-1] == "approved"
    assert len(fake.sessions) == 2  # two separate invocations; state came from the saver
    assert g.region == "us-east-2"  # taken from the runtime ARN


async def test_runtime_rejects_bad_payload() -> None:
    graph = build_graph(gateway(Scripted("m", [])), collect_update, InMemorySaver())
    out = await handle({"action": "explode"}, graph)
    assert out["error"] and out["updates"] == []


async def test_invocation_failure_marks_remediation_failed() -> None:
    class Broken:
        def invoke_agent_runtime(self, **kw: Any) -> Any:
            raise RuntimeError("AccessDeniedException")

    updates: list[dict[str, Any]] = []

    async def update(_: str, **fields: Any) -> None:
        updates.append(fields)

    g = AgentCoreGraph("arn", update, Broken())
    await g.ainvoke({"remediation_id": "r"}, {"configurable": {"thread_id": "r"}})
    assert updates[-1]["status"] == "failed" and "AccessDenied" in updates[-1]["error"]
