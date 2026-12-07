"""Local stand-in for the remediation graph when it runs on AgentCore (AGENT_RUNTIME=agentcore).

It has the one method the runner uses, `ainvoke(input, config)`, so app/remediation/runner.py
and the worker jobs are unchanged: the runner still builds the initial state locally (it
reads Postgres and the source checkout) and still resumes with `Command(resume=decision)`.
This class ships both to the runtime and writes the status updates it returns to Postgres.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.types import Command

Updater = Callable[..., Awaitable[None]]


class AgentCoreGraph:
    def __init__(self, runtime_arn: str, update: Updater, client: Any = None) -> None:
        self.runtime_arn = runtime_arn
        # the runtime's own region (arn:aws:bedrock-agentcore:<region>:...), which can differ
        # from the region used for Bedrock model calls
        self.region = runtime_arn.split(":")[3] if runtime_arn.count(":") >= 5 else "us-east-1"
        self.update = update
        self._client = client  # injectable for tests

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            # an invocation runs the whole generate -> validate -> repair loop: allow minutes
            self._client = boto3.client(
                "bedrock-agentcore",
                region_name=self.region,
                config=Config(read_timeout=900, retries={"max_attempts": 1}),
            )
        return self._client

    async def ainvoke(self, graph_input: Any, config: dict[str, Any]) -> dict[str, Any]:
        rid: str = config["configurable"]["thread_id"]
        if isinstance(graph_input, Command):
            payload = {"action": "resume", "remediation_id": rid, "decision": graph_input.resume}
        else:
            payload = {"action": "start", "state": graph_input}
        try:
            result = await asyncio.to_thread(self._invoke, rid, payload)
        except Exception as e:  # network, auth, runtime errors: the remediation fails visibly
            await self.update(
                rid, status="failed", error=f"AgentCore invocation failed: {e}"[:2000]
            )
            return {}
        for fields in result.get("updates", []):
            await self.update(rid, **fields)
        if result.get("error"):
            await self.update(rid, status="failed", error=f"AgentCore: {result['error']}"[:2000])
        return result

    def _invoke(self, rid: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._get_client().invoke_agent_runtime(
            agentRuntimeArn=self.runtime_arn,
            runtimeSessionId=rid,  # uuid = 36 chars (the service requires >= 33)
            payload=json.dumps(payload).encode(),
        )
        body = resp["response"]
        raw = body.read() if hasattr(body, "read") else body
        return json.loads(raw)  # type: ignore[no-any-return]
