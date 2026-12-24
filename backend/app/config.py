from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# What APP_PROFILE=aws changes (Phase A: the LLM). Storage, checkpointer and agent runtime
# switches join this table as later phases land (docs/AWS_PLAN.md).
AWS_PROFILE_DEFAULTS: dict[str, object] = {
    "llm_provider": "bedrock",
    "llm_fallback_provider": "none",  # no local Ollama on AWS
    "agent_runtime": "agentcore",
}


class Settings(BaseSettings):
    """All configuration comes from environment variables (12-factor)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    postgres_user: str = "incidentlens"
    postgres_password: str = "incidentlens"
    postgres_db: str = "incidentlens"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    db_pool_size: int = 10
    db_max_overflow: int = 10

    redis_url: str = "redis://localhost:6379/0"

    # ---- deployment profile ----
    # local: Docker + Ollama/Gemini, $0. aws: same code, managed services (docs/AWS_PLAN.md).
    # The profile only picks defaults; every individual switch below can still be overridden.
    app_profile: Literal["local", "aws"] = "local"

    llm_provider: Literal["gemini", "ollama", "vllm", "bedrock", "mock"] = "gemini"
    llm_fallback_provider: Literal["gemini", "ollama", "vllm", "bedrock", "mock", "none"] = "ollama"
    # Amazon Bedrock (credentials: ~/.aws locally, the IAM role on AWS; never in .env)
    aws_region: str = "us-east-1"
    # cross-region inference profile id (`aws bedrock list-inference-profiles`), e.g.
    # us.amazon.nova-micro-v1:0 is cheaper; Anthropic models need a one-time use-case form
    bedrock_model: str = "us.amazon.nova-lite-v1:0"
    # fixes need a stronger model than ranking causes ("" = same as bedrock_model)
    remediation_bedrock_model: str = "us.amazon.nova-pro-v1:0"
    # where the remediation (fix) agent runs: in the worker, or on Bedrock AgentCore Runtime
    # (deploy: infra/agentcore/deploy.sh, which prints the ARN)
    agent_runtime: Literal["local", "agentcore"] = "local"
    agentcore_runtime_arn: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_keep_alive: str = "30m"  # keep the model in GPU memory between incidents
    ollama_num_ctx: int = 8192
    vllm_base_url: str = "http://localhost:8000"
    vllm_model: str = "Qwen/Qwen3-0.6B"
    # free-tier quota guard (check current limits in Google AI Studio)
    gemini_rpm: int = 10
    gemini_rpd: int = 250
    llm_timeout_s: float = 120.0
    llm_max_retries: int = 2
    llm_concurrency: int = 4  # per provider, per process
    circuit_failure_threshold: int = 3
    circuit_cooldown_s: float = 60.0
    # mock provider (load tests): no network, configurable latency and failure injection
    mock_llm_latency_ms: int = 3000
    mock_llm_error_rate: float = 0.0
    mock_llm_rate_limit_rate: float = 0.0

    # ---- auth ----
    auth_enabled: bool = True
    jwt_secret: str = (
        "dev-insecure-change-me-0123456789abcdef"  # set a real secret outside local dev
    )
    jwt_ttl_min: int = 720
    # "user:password:role,..." created at startup if missing (role: viewer|responder|admin)
    bootstrap_users: str = ""
    # shared key for machine endpoints (Alertmanager webhook, deploy pipeline); empty = open
    ingest_api_key: str = ""
    login_attempts_per_min: int = 10

    # ---- incidents / analysis ----
    loki_url: str = "http://loki:3100"
    prometheus_url: str = "http://prometheus:9090"
    incident_window_min: int = 15  # related alerts within this window join one incident
    # a DEPENDENCY alerting later than this after the incident start is a new failure
    incident_cascade_window_s: int = 120
    analysis_defer_s: int = 20  # wait for sibling alerts before analysing (like group_wait)
    analysis_rerank: bool = True
    semantic_cache_enabled: bool = True  # disable for eval replays
    semantic_cache_threshold: float = 0.97
    semantic_cache_ttl_s: int = 1800

    # ---- remediation (fix proposals, human-approved) ----
    # read-only checkout of the services' source; files per service come from topology.yaml
    remediation_source_root: str = "/src"
    # writing code needs a bigger model than ranking causes: llama3.2 3B mostly invents the
    # code it quotes, llama3 8B produced a valid patch 3/3 times on the same prompt ("" = same
    # model as analysis)
    remediation_ollama_model: str = "llama3:latest"
    remediation_max_attempts: int = 3  # generate -> validate loops before giving up
    remediation_max_revisions: int = 2  # "request changes" rounds per remediation
    remediation_max_changed_lines: int = 80
    # where the source root sits in the repo, so a downloaded patch applies from the repo root
    remediation_patch_prefix: str = "victim/"

    # ---- knowledge base / ingestion ----
    data_dir: str = "/data"
    model_cache_dir: str = "/models"
    embedding_provider: Literal["fastembed", "ollama"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 32
    # ONNX Runtime defaults to one thread per core: a single rerank would then saturate the
    # whole machine and starve the API's I/O. Bound CPU inference explicitly.
    onnx_threads: int = 2
    ollama_embedding_model: str = "nomic-embed-text"
    # fixed_token | recursive | heading_aware | postmortem_sections
    chunker: str = "heading_aware"
    chunk_size: int = 300  # approximate tokens
    chunk_overlap: int = 40

    @model_validator(mode="after")
    def _apply_profile(self) -> "Settings":
        """APP_PROFILE=aws switches the defaults to managed services. Anything set explicitly
        (env var or .env) wins, so a single setting can be flipped without the whole profile."""
        if self.app_profile == "aws":
            for name, value in AWS_PROFILE_DEFAULTS.items():
                if name not in self.model_fields_set:
                    setattr(self, name, value)
        return self

    def remediation_overrides(self) -> dict[str, str]:
        """Settings for the fix-writing gateway: a stronger model than analysis uses."""
        out = {}
        if self.remediation_ollama_model:
            out["ollama_model"] = self.remediation_ollama_model
        if self.remediation_bedrock_model:
            out["bedrock_model"] = self.remediation_bedrock_model
        return out

    @property
    def postgres_dsn(self) -> str:
        """Plain libpq DSN (psycopg), used by the LangGraph Postgres checkpointer."""
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
