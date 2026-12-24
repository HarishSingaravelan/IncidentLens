"""Small load test of incident analysis against a REAL model served by vLLM.

The 2,000-user test in RESULTS.md uses a mock LLM on purpose, to test our own system.
This one tests the model server: it sends the 17 replayed incidents through the same
gateway and prompt as production, several at a time. Start vLLM with
--no-enable-prefix-caching, or later rounds reuse earlier prompts and look too fast.

    cd backend && python ../loadtest/llm_vllm.py
"""

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx

from app.analysis.analyzer import diagnose
from app.analysis.context import RawInputs, assemble_context
from app.config import get_settings
from app.evaluation.metrics import percentile
from app.evaluation.suites import load_cases
from app.llm.gateway import LLMGateway
from app.llm.providers import VLLMProvider
from app.retrieval.types import RetrievalConfig

REPO = Path(__file__).resolve().parents[1]


class Unrecorded(LLMGateway):
    async def _record(self, *args: object, **kwargs: object) -> None:
        """Test traffic does not belong in the llm_calls table."""


async def main() -> None:
    cases = load_cases(REPO / "data" / "golden" / "replay", "*")
    cfg = RetrievalConfig(k=6, rerank=True)
    contexts = [await assemble_context(RawInputs.from_json(c["snapshot"]), cfg) for c in cases]
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=50)) as client:
        for users in (1, 2, 4, 8):
            s = get_settings().model_copy(update={"llm_concurrency": users})
            gateway = Unrecorded([VLLMProvider(s, client)], s)
            gateway.quotas = {}
            slots = asyncio.Semaphore(users)

            async def one(
                ctx: Any, slots: asyncio.Semaphore = slots, gateway: LLMGateway = gateway
            ) -> tuple[float, bool]:
                async with slots:
                    t0 = time.perf_counter()
                    d = await diagnose(ctx, gateway)
                    return time.perf_counter() - t0, d.status == "ready"

            await one(contexts[0])  # warm-up
            t0 = time.perf_counter()
            done = await asyncio.gather(*(one(c) for c in contexts))
            took = time.perf_counter() - t0
            seconds = [t for t, _ in done]
            rows.append(
                {
                    "concurrency": users,
                    "analyses": len(done),
                    "failed": sum(not ok for _, ok in done),
                    "analyses_per_min": round(60 * len(done) / took, 1),
                    "p50_s": round(percentile(seconds, 50), 2),
                    "p95_s": round(percentile(seconds, 95), 2),
                }
            )
            print(json.dumps(rows[-1]), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
