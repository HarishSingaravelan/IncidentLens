from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    llm_provider: Literal["gemini", "ollama", "mock"] = "gemini"
    llm_fallback_provider: Literal["gemini", "ollama", "mock", "none"] = "ollama"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"

    # ---- knowledge base / ingestion ----
    data_dir: str = "/data"
    model_cache_dir: str = "/models"
    embedding_provider: Literal["fastembed", "ollama"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 32
    ollama_embedding_model: str = "nomic-embed-text"
    # fixed_token | recursive | heading_aware | postmortem_sections
    chunker: str = "heading_aware"
    chunk_size: int = 300  # approximate tokens
    chunk_overlap: int = 40

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
