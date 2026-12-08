from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_name: str = "Enterprise AI Knowledge & Workflow Agent"
    environment: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    log_level: str = "INFO"

    auth_secret_key: str | None = None
    auth_access_token_minutes: int = 30
    approval_expiration_minutes: int = 60

    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    database_url: str = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/enterprise_ai"
    )
    database_pool_size: int = 5
    database_max_overflow: int = 10

    mock_llm: bool = True
    max_document_size_bytes: int = 10 * 1024 * 1024
    document_storage_path: str = "data/uploads"
    chunk_size: int = 1000
    chunk_overlap: int = 150
    embedding_dimensions: int = 1536
    rag_top_k: int = 5
    rag_similarity_threshold: float = 0.25

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.upper()

    @field_validator("api_port")
    @classmethod
    def validate_api_port(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("api_port must be between 1 and 65535")
        return value

    def validate_runtime_configuration(self) -> None:
        if self.auth_secret_key and len(self.auth_secret_key) < 32:
            raise ValueError("auth_secret_key must contain at least 32 characters")
        if self.environment.lower() != "development" and not self.auth_secret_key:
            raise RuntimeError(
                "AUTH_SECRET_KEY is required outside development environment"
            )
        if self.auth_access_token_minutes <= 0:
            raise ValueError("auth_access_token_minutes must be greater than zero")
        if self.approval_expiration_minutes <= 0:
            raise ValueError("approval_expiration_minutes must be greater than zero")
        if not self.openai_api_key and not self.mock_llm:
            raise RuntimeError("OPENAI_API_KEY is required when mock_llm=false")
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be greater than zero")
        if not 0 <= self.chunk_overlap < self.chunk_size:
            raise ValueError(
                "chunk_overlap must be non-negative and smaller than chunk_size"
            )
        if self.embedding_dimensions != 1536:
            raise ValueError(
                "embedding_dimensions must remain 1536 to match "
                "DocumentChunks.embedding"
            )
        if self.max_document_size_bytes <= 0:
            raise ValueError("max_document_size_bytes must be greater than zero")
        if self.rag_top_k <= 0:
            raise ValueError("rag_top_k must be greater than zero")
        if not -1.0 <= self.rag_similarity_threshold <= 1.0:
            raise ValueError("rag_similarity_threshold must be between -1 and 1")


@lru_cache
def get_settings() -> Settings:
    return Settings()
