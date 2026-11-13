import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LLMRequest:
    system: str
    prompt: str
    purpose: str  # analysis | ask | judge | rewrite
    json_schema: dict[str, Any] | None = None  # ask for JSON matching this schema
    temperature: float = 0.2
    max_tokens: int = 1500
    incident_id: uuid.UUID | None = None


@dataclass
class Attempt:
    provider: str
    model: str
    status: str  # ok | rate_limited | error | circuit_open | not_configured
    latency_ms: int
    error: str | None = None


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    prompt_tokens: int | None
    output_tokens: int | None
    latency_ms: int
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def fallback_used(self) -> bool:
        return any(a.status != "ok" for a in self.attempts)


class ProviderError(Exception):
    """Base for provider failures. `retryable`: worth trying the same provider again."""

    retryable = False
    status = "error"


class RateLimited(ProviderError):
    """Provider said 429, or our own quota guard says we'd exceed the free tier.
    Not retried on the same provider: go to the fallback straight away."""

    status = "rate_limited"


class ProviderUnavailable(ProviderError):
    """Timeouts, connection errors, 5xx: transient, retry with backoff."""

    retryable = True


class NotConfigured(ProviderError):
    """e.g. no Gemini API key. Skip silently to the next provider."""

    status = "not_configured"


class CircuitOpen(ProviderError):
    status = "circuit_open"


class AllProvidersFailed(Exception):
    def __init__(self, attempts: list[Attempt]) -> None:
        self.attempts = attempts
        summary = ", ".join(f"{a.provider}:{a.status}" for a in attempts)
        super().__init__(f"all LLM providers failed ({summary})")
