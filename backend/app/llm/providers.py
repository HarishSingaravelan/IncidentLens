"""LLM providers: Gemini (REST), Ollama (local), vLLM (OpenAI-compatible), Bedrock (AWS),
Mock (load tests). One small interface."""

import asyncio
import json
import random
import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.llm.types import (
    LLMRequest,
    NotConfigured,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
)


@dataclass
class RawCompletion:
    text: str
    prompt_tokens: int | None
    output_tokens: int | None


class Provider(Protocol):
    name: str
    model: str

    async def complete(self, req: LLMRequest) -> RawCompletion: ...


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve $ref/$defs and drop decoration keys: some backends only accept plain schemas."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items() if k not in {"$defs", "title", "default"}}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)  # type: ignore[no-any-return]


def _classify_http(status: int, body: str, provider: str) -> ProviderError:
    if status == 429:
        return RateLimited(f"{provider} 429: {body[:200]}")
    if status >= 500:
        return ProviderUnavailable(f"{provider} {status}: {body[:200]}")
    return ProviderError(f"{provider} {status}: {body[:300]}")  # 4xx: our bug, don't retry


class GeminiProvider:
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, s: Settings, client: httpx.AsyncClient) -> None:
        self.model = s.gemini_model
        self._key = s.gemini_api_key
        self._client = client
        self._timeout = s.llm_timeout_s

    async def complete(self, req: LLMRequest) -> RawCompletion:
        if not self._key:
            raise NotConfigured("GEMINI_API_KEY not set")
        gen: dict[str, Any] = {"temperature": req.temperature, "maxOutputTokens": req.max_tokens}
        if req.json_schema is not None:
            gen["responseMimeType"] = "application/json"
        body = {
            "systemInstruction": {"parts": [{"text": req.system}]},
            "contents": [{"role": "user", "parts": [{"text": req.prompt}]}],
            "generationConfig": gen,
        }
        try:
            r = await self._client.post(
                self.URL.format(model=self.model),
                json=body,
                headers={"x-goog-api-key": self._key},  # header, never in the URL/logs
                timeout=self._timeout,
            )
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise ProviderUnavailable(f"gemini: {type(e).__name__}") from e
        if r.status_code != 200:
            raise _classify_http(r.status_code, r.text, "gemini")
        data = r.json()
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError) as e:
            reason = data.get("candidates", [{}])[0].get("finishReason", "unknown")
            raise ProviderError(f"gemini returned no text (finishReason={reason})") from e
        usage = data.get("usageMetadata", {})
        return RawCompletion(text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))


class OllamaProvider:
    name = "ollama"

    def __init__(self, s: Settings, client: httpx.AsyncClient) -> None:
        self.model = s.ollama_model
        self._base = s.ollama_base_url.rstrip("/")
        self._client = client
        self._timeout = s.llm_timeout_s
        self._keep_alive = s.ollama_keep_alive
        self._num_ctx = s.ollama_num_ctx

    async def complete(self, req: LLMRequest) -> RawCompletion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.prompt},
            ],
            "stream": False,
            "keep_alive": self._keep_alive,
            "options": {
                "temperature": req.temperature,
                "num_predict": req.max_tokens,
                "num_ctx": self._num_ctx,
            },
        }
        if req.json_schema is not None:
            # constrained decoding: the model can only emit JSON matching the schema
            body["format"] = inline_refs(req.json_schema)
        try:
            r = await self._client.post(f"{self._base}/api/chat", json=body, timeout=self._timeout)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise ProviderUnavailable(f"ollama: {type(e).__name__}") from e
        if r.status_code != 200:
            raise _classify_http(r.status_code, r.text, "ollama")
        data = r.json()
        return RawCompletion(
            data["message"]["content"], data.get("prompt_eval_count"), data.get("eval_count")
        )


class VLLMProvider:
    """A vLLM server, over its OpenAI-compatible API."""

    name = "vllm"

    def __init__(self, s: Settings, client: httpx.AsyncClient) -> None:
        self.model = s.vllm_model
        self._base = s.vllm_base_url.rstrip("/")
        self._client = client
        self._timeout = s.llm_timeout_s

    async def complete(self, req: LLMRequest) -> RawCompletion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.prompt},
            ],
            "temperature": req.temperature,
            "max_tokens": req.max_tokens,
            # Qwen3 writes hidden reasoning first unless told not to; other models ignore this
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if req.json_schema is not None:
            # constrained decoding: the model can only emit JSON matching the schema
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": inline_refs(req.json_schema)},
            }
        try:
            r = await self._client.post(
                f"{self._base}/v1/chat/completions", json=body, timeout=self._timeout
            )
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise ProviderUnavailable(f"vllm: {type(e).__name__}") from e
        if r.status_code != 200:
            raise _classify_http(r.status_code, r.text, "vllm")
        data = r.json()
        usage = data.get("usage") or {}
        return RawCompletion(
            data["choices"][0]["message"]["content"] or "",
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )


class BedrockProvider:
    """Amazon Bedrock through the Converse API: one request shape for every model family
    (Nova, Claude, Llama...), so switching models is a config change (BEDROCK_MODEL).

    No API key: boto3 finds credentials the standard way (env vars, ~/.aws profile locally,
    the task's IAM role on ECS/AgentCore). boto3 is synchronous, so calls run in a thread.
    Bedrock has no generic JSON mode; the gateway's schema-in-prompt + validation + repair
    turn handle structure, as for any provider.
    """

    name = "bedrock"
    # error codes -> our error taxonomy (what the gateway retries or skips)
    _THROTTLED = frozenset(
        {
            "ThrottlingException",
            "TooManyRequestsException",
            "ServiceQuotaExceededException",
        }
    )
    _TRANSIENT = frozenset(
        {
            "ServiceUnavailableException",
            "InternalServerException",
            "ModelNotReadyException",
            "ModelTimeoutException",
        }
    )
    _NOT_READY = frozenset(
        {"AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException"}
    )

    def __init__(self, s: Settings, client: Any = None) -> None:
        self.model = s.bedrock_model
        self._region = s.aws_region
        self._timeout = s.llm_timeout_s
        self._client = client  # injectable for tests; created lazily otherwise

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3  # optional dependency: only needed when Bedrock is used
            from botocore.config import Config

            self._client = boto3.client(
                "bedrock-runtime",
                region_name=self._region,
                config=Config(read_timeout=self._timeout, retries={"max_attempts": 1}),
            )
        return self._client

    async def complete(self, req: LLMRequest) -> RawCompletion:
        try:
            client = self._get_client()
        except ImportError as e:
            raise NotConfigured("boto3 not installed (pip install boto3)") from e
        kwargs: dict[str, Any] = {
            "modelId": self.model,
            "messages": [{"role": "user", "content": [{"text": req.prompt}]}],
            "inferenceConfig": {"temperature": req.temperature, "maxTokens": req.max_tokens},
        }
        if req.system:  # Bedrock rejects an empty system block; other providers ignore it
            kwargs["system"] = [{"text": req.system}]
        try:
            data = await asyncio.to_thread(client.converse, **kwargs)
        except Exception as e:  # botocore errors, classified without importing botocore
            raise self._classify(e) from e
        try:
            parts = data["output"]["message"]["content"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, TypeError) as e:
            raise ProviderError(
                f"bedrock returned no text (stopReason={data.get('stopReason')})"
            ) from e
        usage = data.get("usage", {})
        return RawCompletion(text, usage.get("inputTokens"), usage.get("outputTokens"))

    def _classify(self, e: Exception) -> ProviderError:
        kind = type(e).__name__
        code = (
            getattr(e, "response", {}).get("Error", {}).get("Code", "")
            if hasattr(e, "response")
            else ""
        )
        msg = f"bedrock {code or kind}: {str(e)[:200]}"
        if code in self._THROTTLED:
            return RateLimited(msg)
        if code in self._TRANSIENT:
            return ProviderUnavailable(msg)
        if code in self._NOT_READY or kind in {"NoCredentialsError", "NoRegionError"}:
            return NotConfigured(msg)  # no access / no credentials: skip to the fallback
        if kind in {"EndpointConnectionError", "ReadTimeoutError", "ConnectTimeoutError"}:
            return ProviderUnavailable(msg)
        return ProviderError(msg)  # ValidationException etc.: our bug, don't retry


class MockProvider:
    """No network. Latency and failures are configurable, output is schema-valid, so load
    tests exercise our system (queues, pools, fallbacks) without spending real quota."""

    name = "mock"
    model = "mock-1"

    def __init__(self, s: Settings) -> None:
        self._latency = s.mock_llm_latency_ms / 1000
        self._error_rate = s.mock_llm_error_rate
        self._rl_rate = s.mock_llm_rate_limit_rate

    async def complete(self, req: LLMRequest) -> RawCompletion:
        await asyncio.sleep(self._latency * random.uniform(0.7, 1.3))
        roll = random.random()
        if roll < self._rl_rate:
            raise RateLimited("mock 429")
        if roll < self._rl_rate + self._error_rate:
            raise ProviderUnavailable("mock 503")
        if req.json_schema is None:
            return RawCompletion("This is a mock answer.", len(req.prompt) // 4, 8)
        ids = re.findall(r"\[([A-Z]\d+)\]", req.prompt)
        doc = _example_from_schema(inline_refs(req.json_schema), ids)
        return RawCompletion(json.dumps(doc), len(req.prompt) // 4, 120)


def _example_from_schema(schema: dict[str, Any], ids: list[str], key: str = "") -> Any:
    if "anyOf" in schema:
        return _example_from_schema(schema["anyOf"][0], ids, key)
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    if t == "object":
        props = schema.get("properties", {})
        return {k: _example_from_schema(v, ids, k) for k, v in props.items()}
    if t == "array":
        if key == "evidence_ids":
            return ids[:2]
        return [_example_from_schema(schema.get("items", {}), ids, key)]
    if t == "integer":
        return 1
    if t == "number":
        return 0.5
    if t == "boolean":
        return False
    return f"mock {key}".strip()
