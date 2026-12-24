"""LLM access for evals: exactly one configured model, disk-cached, never logged to prod tables.

- No fallback chain: an eval must measure the model it names. If it's unavailable the run
  fails loudly instead of silently mixing in another model's answers.
- Disk cache keyed by (provider, model, system, prompt, schema, sampling params): re-running an
  eval is free and reproducible; changing the prompt or model misses the cache automatically.
"""

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel

from app.config import get_settings
from app.llm.gateway import LLMGateway
from app.llm.providers import (
    BedrockProvider,
    GeminiProvider,
    MockProvider,
    OllamaProvider,
    Provider,
    VLLMProvider,
)
from app.llm.types import Attempt, LLMRequest, LLMResponse


class ModelSpec(BaseModel):
    provider: Literal["ollama", "vllm", "gemini", "bedrock", "mock"] = "ollama"
    model: str = "llama3.2:3b"


class CachedGateway(LLMGateway):
    def __init__(self, provider: Provider, cache_dir: Path) -> None:
        s = get_settings()
        super().__init__([provider], s)
        self.quotas = {}  # eval rate is self-paced; a cache makes reruns free anyway
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.hits = 0
        self.misses = 0

    def _key(self, req: LLMRequest) -> str:
        p = self.providers[0]
        material = json.dumps(
            [
                p.name,
                p.model,
                req.system,
                req.prompt,
                req.json_schema,
                req.temperature,
                req.max_tokens,
            ],
            sort_keys=True,
        )
        return hashlib.sha256(material.encode()).hexdigest()

    async def complete(self, req: LLMRequest) -> LLMResponse:
        path = self.cache_dir / f"{self._key(req)}.json"
        if path.exists():
            self.hits += 1
            d = json.loads(path.read_text(encoding="utf-8"))
            d["attempts"] = [Attempt(**a) for a in d["attempts"]]
            return LLMResponse(**d)
        self.misses += 1
        resp = await super().complete(req)
        path.write_text(json.dumps(asdict(resp)), encoding="utf-8")
        return resp

    async def _record(self, *args: object, **kwargs: object) -> None:
        """Eval calls are not production traffic: keep them out of llm_calls."""
        return None


def make_gateway(spec: ModelSpec, cache_dir: Path, client: httpx.AsyncClient) -> CachedGateway:
    s = get_settings()
    provider: Provider
    if spec.provider == "ollama":
        provider = OllamaProvider(s.model_copy(update={"ollama_model": spec.model}), client)
    elif spec.provider == "vllm":
        provider = VLLMProvider(s.model_copy(update={"vllm_model": spec.model}), client)
    elif spec.provider == "gemini":
        provider = GeminiProvider(s.model_copy(update={"gemini_model": spec.model}), client)
    elif spec.provider == "bedrock":
        provider = BedrockProvider(s.model_copy(update={"bedrock_model": spec.model}))
    else:
        provider = MockProvider(s.model_copy(update={"mock_llm_latency_ms": 0}))
    folder = f"{spec.provider}-{re.sub(r'[:/]', '_', spec.model)}"
    return CachedGateway(provider, cache_dir / folder)
