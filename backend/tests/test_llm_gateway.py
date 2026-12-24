import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.llm.gateway import CircuitBreaker, LLMGateway, QuotaGuard, extract_json
from app.llm.providers import MockProvider, RawCompletion, VLLMProvider, inline_refs
from app.llm.types import (
    AllProvidersFailed,
    LLMRequest,
    NotConfigured,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
)
from app.models import LLMCall
from app.redis_client import redis


class Scripted:
    """Provider that replays a script of results/exceptions."""

    def __init__(self, name: str, script: list[Any]) -> None:
        self.name = name
        self.model = f"{name}-model"
        self.script = list(script)
        self.calls = 0

    async def complete(self, req: LLMRequest) -> RawCompletion:
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return RawCompletion(item, 10, 5)


def gateway(*providers: Scripted, **overrides: Any) -> LLMGateway:
    s = get_settings().model_copy(update={"llm_max_retries": 2, **overrides})
    gw = LLMGateway(list(providers), s)
    gw.quotas = {}  # quota tested separately
    return gw


REQ = LLMRequest(system="s", prompt="p", purpose="analysis")


@pytest.fixture(autouse=True)
async def fast_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("app.llm.gateway.asyncio.sleep", no_sleep)


async def test_primary_success(db: None) -> None:
    p = Scripted("gemini", ["hello"])
    resp = await gateway(p).complete(REQ)
    assert resp.text == "hello" and resp.provider == "gemini" and not resp.fallback_used
    async with SessionLocal() as s:
        rows = (await s.scalars(select(LLMCall))).all()
    assert [(r.provider, r.status, r.prompt_tokens) for r in rows] == [("gemini", "ok", 10)]


async def test_rate_limit_goes_straight_to_fallback(db: None) -> None:
    primary = Scripted("gemini", [RateLimited("429")])
    fallback = Scripted("ollama", ["from ollama"])
    resp = await gateway(primary, fallback).complete(REQ)
    assert resp.provider == "ollama" and resp.fallback_used
    assert primary.calls == 1  # a 429 is not retried on the same provider
    assert [a.status for a in resp.attempts] == ["rate_limited", "ok"]


async def test_not_configured_skips_silently(db: None) -> None:
    resp = await gateway(
        Scripted("gemini", [NotConfigured("no key")]), Scripted("ollama", ["ok"])
    ).complete(REQ)
    assert resp.provider == "ollama"


async def test_transient_errors_are_retried(db: None) -> None:
    p = Scripted(
        "ollama", [ProviderUnavailable("503"), ProviderUnavailable("timeout"), "third time lucky"]
    )
    resp = await gateway(p).complete(REQ)
    assert resp.text == "third time lucky" and p.calls == 3


async def test_client_errors_are_not_retried(db: None) -> None:
    p = Scripted("gemini", [ProviderError("400 bad request")])
    with pytest.raises(AllProvidersFailed) as exc:
        await gateway(p).complete(REQ)
    assert p.calls == 1
    assert "gemini:error" in str(exc.value)


async def test_circuit_opens_and_skips_provider(db: None) -> None:
    primary = Scripted("gemini", [ProviderError("boom")] * 3)
    fallback = Scripted("ollama", ["a", "b", "c", "d"])
    gw = gateway(primary, fallback, circuit_failure_threshold=3, circuit_cooldown_s=3600)
    for _ in range(4):
        await gw.complete(REQ)
    assert primary.calls == 3  # 4th request never reached the broken provider
    assert fallback.calls == 4


def test_circuit_half_open_after_cooldown() -> None:
    cb = CircuitBreaker(threshold=1, cooldown_s=0)
    cb.failure()
    assert cb.allow()  # cooldown 0 -> half-open immediately
    cb.success()
    assert cb.opened_at is None and cb.failures == 0


async def test_quota_guard_blocks_over_limit() -> None:
    await redis.flushdb()
    guard = QuotaGuard("gemini-test", rpm=2, rpd=100)
    await guard.reserve()
    await guard.reserve()
    with pytest.raises(RateLimited, match="2/min"):
        await guard.reserve()


class Answer(BaseModel):
    cause: str
    confidence: float


async def test_complete_json_repairs_invalid_output(db: None) -> None:
    p = Scripted(
        "ollama", ['{"cause": "x"}', '```json\n{"cause": "pool leak", "confidence": 0.8}\n```']
    )
    parsed, resp = await gateway(p).complete_json(
        LLMRequest(system="s", prompt="p", purpose="analysis"), Answer
    )
    assert parsed == Answer(cause="pool leak", confidence=0.8)
    assert p.calls == 2 and len(resp.attempts) == 2


def test_extract_json() -> None:
    assert json.loads(extract_json('Sure! {"a": {"b": 1}} hope that helps')) == {"a": {"b": 1}}
    with pytest.raises(ValueError):
        extract_json("no json here")


class Nested(BaseModel):
    items: list[Answer]
    evidence_ids: list[str]


async def test_mock_provider_returns_schema_valid_json() -> None:
    s = get_settings().model_copy(update={"mock_llm_latency_ms": 0})
    raw = await MockProvider(s).complete(
        LLMRequest(
            system="s",
            prompt="evidence [L1] and [K2]",
            purpose="analysis",
            json_schema=Nested.model_json_schema(),
        )
    )
    parsed = Nested.model_validate_json(raw.text)
    assert parsed.evidence_ids == ["L1", "K2"]


def test_inline_refs_removes_defs() -> None:
    schema = inline_refs(Nested.model_json_schema())
    assert "$defs" not in json.dumps(schema) and "$ref" not in json.dumps(schema)
    assert schema["properties"]["items"]["items"]["properties"]["cause"]["type"] == "string"


# ---------- Bedrock provider (no network: a fake boto3 client) ----------


class FakeClientError(Exception):
    """Shaped like botocore.exceptions.ClientError."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}


class FakeBedrock:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.kwargs: dict[str, Any] = {}

    def converse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_bedrock_converse_request_and_usage() -> None:
    from app.llm.providers import BedrockProvider

    fake = FakeBedrock(
        {
            "output": {"message": {"content": [{"text": '{"a": 1}'}]}},
            "usage": {"inputTokens": 120, "outputTokens": 9},
        }
    )
    p = BedrockProvider(get_settings(), client=fake)
    raw = await p.complete(LLMRequest(system="sys", prompt="hi", purpose="ask", max_tokens=50))
    assert raw.text == '{"a": 1}' and (raw.prompt_tokens, raw.output_tokens) == (120, 9)
    assert fake.kwargs["modelId"] == get_settings().bedrock_model
    assert fake.kwargs["system"] == [{"text": "sys"}]
    assert fake.kwargs["inferenceConfig"]["maxTokens"] == 50


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("ThrottlingException", RateLimited),
        ("ServiceUnavailableException", ProviderUnavailable),
        ("ModelNotReadyException", ProviderUnavailable),
        ("AccessDeniedException", NotConfigured),  # e.g. account still being verified
        ("ValidationException", ProviderError),
    ],
)
async def test_bedrock_error_mapping(code: str, expected: type[ProviderError]) -> None:
    from app.llm.providers import BedrockProvider

    p = BedrockProvider(get_settings(), client=FakeBedrock(FakeClientError(code)))
    with pytest.raises(expected) as ei:
        await p.complete(LLMRequest(system="s", prompt="p", purpose="ask"))
    assert type(ei.value) is expected


async def test_bedrock_falls_back_when_not_ready() -> None:
    """No Bedrock access yet -> skipped without tripping the breaker, fallback answers."""
    from app.llm.providers import BedrockProvider

    bedrock = BedrockProvider(
        get_settings(), client=FakeBedrock(FakeClientError("AccessDeniedException"))
    )
    backup = Scripted("ollama", ["fine"])
    gw = LLMGateway([bedrock, backup], get_settings())
    resp = await gw.complete(LLMRequest(system="s", prompt="p", purpose="ask"))
    assert resp.provider == "ollama" and resp.fallback_used
    assert gw.breakers["bedrock"].failures == 0


def test_aws_profile_defaults_and_explicit_override() -> None:
    from app.config import Settings

    s = Settings(_env_file=None, app_profile="aws")
    assert (s.llm_provider, s.llm_fallback_provider) == ("bedrock", "none")
    s2 = Settings(_env_file=None, app_profile="aws", llm_fallback_provider="ollama")
    assert s2.llm_fallback_provider == "ollama"  # an explicit setting beats the profile
    local = Settings(_env_file=None)
    assert local.llm_provider == "gemini"


def test_remediation_overrides_use_stronger_models() -> None:
    from app.config import Settings

    s = Settings(_env_file=None, remediation_bedrock_model="us.amazon.nova-pro-v1:0")
    fix = s.model_copy(update=s.remediation_overrides())
    assert fix.bedrock_model == "us.amazon.nova-pro-v1:0"
    assert fix.ollama_model == s.remediation_ollama_model


async def test_bedrock_omits_empty_system_prompt() -> None:
    from app.llm.providers import BedrockProvider

    fake = FakeBedrock({"output": {"message": {"content": [{"text": "ok"}]}}, "usage": {}})
    await BedrockProvider(get_settings(), client=fake).complete(
        LLMRequest(system="", prompt="p", purpose="ask")
    )
    assert "system" not in fake.kwargs


def vllm(handler: Any) -> VLLMProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return VLLMProvider(get_settings(), client)


async def test_vllm_request_and_usage() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content), path=request.url.path)
        choice = {"message": {"content": '{"a": 1}'}}
        usage = {"prompt_tokens": 120, "completion_tokens": 9}
        return httpx.Response(200, json={"choices": [choice], "usage": usage})

    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    raw = await vllm(handler).complete(
        LLMRequest(system="sys", prompt="hi", purpose="ask", max_tokens=50, json_schema=schema)
    )
    assert raw.text == '{"a": 1}' and (raw.prompt_tokens, raw.output_tokens) == (120, 9)
    assert seen["path"] == "/v1/chat/completions" and seen["max_tokens"] == 50
    assert [m["role"] for m in seen["messages"]] == ["system", "user"]
    assert seen["response_format"]["json_schema"]["schema"] == schema


@pytest.mark.parametrize(
    ("status", "expected"),
    [(429, RateLimited), (503, ProviderUnavailable), (400, ProviderError)],
)
async def test_vllm_error_mapping(status: int, expected: type[ProviderError]) -> None:
    p = vllm(lambda _: httpx.Response(status, text="no"))
    with pytest.raises(expected) as ei:
        await p.complete(LLMRequest(system="s", prompt="p", purpose="ask"))
    assert type(ei.value) is expected
