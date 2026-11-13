"""The structured output the LLM must produce, and its mapping to eval labels."""

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "db_pool_exhaustion",
    "bad_config_deploy",
    "buggy_deploy",
    "memory_leak",
    "upstream_timeout",
    "latency_cascade",
    "cache_stampede",
    "capacity",
    "other",
]
ServiceName = Literal[
    "gateway", "orders", "payments", "inventory", "payment-provider", "shop-redis", "unknown"
]

CATEGORY_GUIDE: dict[str, str] = {
    "db_pool_exhaustion": "database connections leaked or held too long; the pool is exhausted",
    "bad_config_deploy": "a deploy changed configuration (URL, port, env var) so calls fail",
    "buggy_deploy": "a deploy shipped a code or data bug that raises exceptions",
    "memory_leak": "memory grows with traffic until the process is OOM-killed and restarts",
    "upstream_timeout": "an external dependency is slow or down; calls to it time out",
    "latency_cascade": (
        "a service became slow (no deploy/config cause) and slowness spreads to callers"
    ),
    "cache_stampede": "cache entries are lost or evicted so the backing service is overloaded",
    "capacity": "a genuine traffic increase beyond capacity",
    "other": "none of the above",
}


class HypothesisOut(BaseModel):
    cause: str = Field(description="one sentence: what broke and why")
    category: Category
    origin_service: ServiceName = Field(
        description="service where the fault originates; for an external dependency failure, "
        "the external dependency itself"
    )
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(description="ids of the evidence supporting this, e.g. L1, D1")
    reasoning: str = Field(description="2-3 sentences linking the evidence to the cause")
    next_steps: list[str] = Field(description="concrete actions for the on-call engineer")


class AnalysisOut(BaseModel):
    summary: str = Field(description="2 sentences: what is happening and the most likely cause")
    hypotheses: list[HypothesisOut] = Field(min_length=1, max_length=3)
    insufficient_evidence: bool = False


# external/infra components are attributed to the service that owns the relationship,
# matching the ground-truth labels of the chaos scenarios
_OWNER = {
    ("payment-provider", "upstream_timeout"): "payments",
    ("shop-redis", "cache_stampede"): "orders",
}


def to_label(origin_service: str, category: str) -> str:
    """('payment-provider', 'upstream_timeout') -> 'payments.upstream_timeout'"""
    return f"{_OWNER.get((origin_service, category), origin_service)}.{category}"
