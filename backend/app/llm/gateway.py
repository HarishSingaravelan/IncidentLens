"""LLM gateway: every LLM call in the system goes through here.

request ─▶ provider chain (primary, then fallback)
             for each provider:
               circuit open?        → skip
               quota guard (Redis)  → over free-tier RPM/RPD? skip, don't waste a call
               concurrency cap      → bounded in-flight calls per provider
               call with retries    → only for transient errors (timeouts, 5xx)
               429                  → straight to the next provider
           every attempt is logged to llm_calls
"""

import asyncio
import json
import random
import re
import time
from datetime import UTC, datetime
from functools import lru_cache
from typing import TypeVar

import httpx
import structlog
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.llm.providers import (
    BedrockProvider,
    GeminiProvider,
    MockProvider,
    OllamaProvider,
    Provider,
    VLLMProvider,
)
from app.llm.types import (
    AllProvidersFailed,
    Attempt,
    CircuitOpen,
    LLMRequest,
    LLMResponse,
    ProviderError,
    RateLimited,
)
from app.models import LLMCall
from app.redis_client import redis

log = structlog.get_logger()
T = TypeVar("T", bound=BaseModel)

LLM_CALLS = Counter("llm_calls", "LLM call attempts", ["provider", "purpose", "status"])
LLM_LATENCY = Histogram(
    "llm_call_seconds",
    "LLM call latency (successful attempts)",
    ["provider", "purpose"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
LLM_TOKENS = Counter("llm_tokens", "Tokens processed", ["provider", "direction"])


class CircuitBreaker:
    """Per-process, per-provider. Opens after N consecutive failures; after the cooldown one
    trial call is let through (half-open); success closes it again."""

    def __init__(self, threshold: int, cooldown_s: float) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self.failures = 0
        self.opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        return time.monotonic() - self.opened_at >= self.cooldown_s  # half-open trial

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()


class QuotaGuard:
    """Fixed-window counters in Redis, shared by every api/worker replica. A slot is
    reserved (INCR) before the call, so concurrent workers can't overshoot together."""

    def __init__(self, provider: str, rpm: int, rpd: int) -> None:
        self.provider, self.rpm, self.rpd = provider, rpm, rpd

    async def reserve(self) -> None:
        now = datetime.now(UTC)
        minute_key = f"llm:quota:{self.provider}:m:{now:%Y%m%d%H%M}"
        day_key = f"llm:quota:{self.provider}:d:{now:%Y%m%d}"
        async with redis.pipeline(transaction=True) as p:
            p.incr(minute_key)
            p.expire(minute_key, 120)
            p.incr(day_key)
            p.expire(day_key, 172800)
            minute, _, day, _ = await p.execute()
        if minute > self.rpm:
            raise RateLimited(f"quota guard: {self.provider} {self.rpm}/min reached")
        if day > self.rpd:
            raise RateLimited(f"quota guard: {self.provider} {self.rpd}/day reached")


class LLMGateway:
    def __init__(self, providers: list[Provider], s: Settings) -> None:
        self.providers = providers
        self.max_retries = s.llm_max_retries
        self.breakers = {
            p.name: CircuitBreaker(s.circuit_failure_threshold, s.circuit_cooldown_s)
            for p in providers
        }
        self.semaphores = {p.name: asyncio.Semaphore(s.llm_concurrency) for p in providers}
        self.quotas = {"gemini": QuotaGuard("gemini", s.gemini_rpm, s.gemini_rpd)}

    async def complete(self, req: LLMRequest) -> LLMResponse:
        attempts: list[Attempt] = []
        for provider in self.providers:
            try:
                resp = await self._try_provider(provider, req, attempts)
            except ProviderError:
                continue  # recorded in attempts; next provider
            resp.attempts = attempts
            return resp
        raise AllProvidersFailed(attempts)

    async def _try_provider(
        self, provider: Provider, req: LLMRequest, attempts: list[Attempt]
    ) -> LLMResponse:
        breaker = self.breakers[provider.name]
        for attempt in range(self.max_retries + 1):
            start = time.perf_counter()
            try:
                if not breaker.allow():
                    raise CircuitOpen(f"{provider.name} circuit open")
                if quota := self.quotas.get(provider.name):
                    await quota.reserve()
                async with self.semaphores[provider.name]:
                    raw = await provider.complete(req)
            except ProviderError as e:
                ms = int((time.perf_counter() - start) * 1000)
                attempts.append(Attempt(provider.name, provider.model, e.status, ms, str(e)[:300]))
                LLM_CALLS.labels(provider.name, req.purpose, e.status).inc()
                await self._record(provider, req, e.status, ms, None, None)
                if e.status == "error":  # 429s / missing config / open circuit don't count
                    breaker.failure()
                log.warning(
                    "llm_attempt_failed",
                    provider=provider.name,
                    status=e.status,
                    error=str(e)[:200],
                )
                if e.retryable and attempt < self.max_retries:
                    await asyncio.sleep(
                        0.5 * 2**attempt + random.uniform(0, 0.3)
                    )  # backoff + jitter
                    continue
                raise
            ms = int((time.perf_counter() - start) * 1000)
            breaker.success()
            attempts.append(Attempt(provider.name, provider.model, "ok", ms))
            LLM_CALLS.labels(provider.name, req.purpose, "ok").inc()
            LLM_LATENCY.labels(provider.name, req.purpose).observe(ms / 1000)
            LLM_TOKENS.labels(provider.name, "in").inc(raw.prompt_tokens or 0)
            LLM_TOKENS.labels(provider.name, "out").inc(raw.output_tokens or 0)
            await self._record(provider, req, "ok", ms, raw.prompt_tokens, raw.output_tokens)
            return LLMResponse(
                raw.text, provider.name, provider.model, raw.prompt_tokens, raw.output_tokens, ms
            )
        raise AssertionError("unreachable")

    async def complete_json(self, req: LLMRequest, model: type[T]) -> tuple[T, LLMResponse]:
        """Ask for JSON matching `model`; validate; on failure retry once with the
        validation error appended (a 'repair' turn)."""
        req.json_schema = model.model_json_schema()
        schema_hint = json.dumps(req.json_schema)
        base_prompt = req.prompt
        req.prompt = (
            f"{base_prompt}\n\nRespond with JSON only, matching this JSON schema:\n{schema_hint}"
        )
        resp = await self.complete(req)
        try:
            return model.model_validate_json(extract_json(resp.text)), resp
        except (ValidationError, ValueError) as e:
            log.warning("llm_json_invalid", provider=resp.provider, error=str(e)[:300])
            req.prompt += (
                f"\n\nYour previous answer was invalid: {str(e)[:500]}\nReturn corrected JSON only."
            )
            resp2 = await self.complete(req)
            resp2.attempts = resp.attempts + resp2.attempts
            return model.model_validate_json(extract_json(resp2.text)), resp2

    async def _record(
        self,
        provider: Provider,
        req: LLMRequest,
        status: str,
        ms: int,
        prompt_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        try:
            async with SessionLocal() as s:
                s.add(
                    LLMCall(
                        provider=provider.name,
                        model=provider.model,
                        purpose=req.purpose,
                        prompt_tokens=prompt_tokens,
                        output_tokens=output_tokens,
                        latency_ms=ms,
                        status=status,
                        incident_id=req.incident_id,
                    )
                )
                await s.commit()
        except Exception:  # bookkeeping must never break the call path
            log.exception("llm_call_record_failed")


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> str:
    """Models sometimes wrap JSON in ``` fences or add a sentence around it."""
    if m := _FENCE.search(text):
        return m.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("no JSON object in response")
    return text[start : end + 1]


def build_providers(s: Settings, client: httpx.AsyncClient) -> list[Provider]:
    def make(name: str) -> Provider:
        if name == "gemini":
            return GeminiProvider(s, client)
        if name == "ollama":
            return OllamaProvider(s, client)
        if name == "vllm":
            return VLLMProvider(s, client)
        if name == "bedrock":
            return BedrockProvider(s)
        return MockProvider(s)

    chain = [make(s.llm_provider)]
    if s.llm_fallback_provider not in ("none", s.llm_provider):
        chain.append(make(s.llm_fallback_provider))
    return chain


@lru_cache
def get_gateway() -> LLMGateway:
    s = get_settings()
    client = httpx.AsyncClient(limits=httpx.Limits(max_connections=50))
    return LLMGateway(build_providers(s, client), s)
