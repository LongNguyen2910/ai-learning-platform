from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_project_root() -> Path:
    """Finds the workspace root directory (containing 'storage' and 'apps')."""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "storage").is_dir() and (parent / "apps").is_dir():
            return parent
    return current.parents[4] if len(current.parents) > 4 else current.parent


PROJECT_ROOT = _find_project_root()


class Settings(BaseSettings):
    # Base paths
    PROJECT_ROOT: Path = PROJECT_ROOT

    # App
    APP_ENV: str = "development"
    DEBUG: bool = True
    SECRET_KEY: str = "dev-secret-key-change-in-production-min-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    # Postgres
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "ai_lms_db"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/ai_lms_db"
    )

    # Qdrant
    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_GRPC_PORT: int = 6334
    QDRANT_COLLECTION_NAME: str = "learning_chunks"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Gemini
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-3.1-flash-lite"
    GEMINI_GUARDRAIL_MODEL: str = "gemini-3.1-flash-lite"
    GUARDRAIL_CLASSIFIER_BACKEND: str = "gemini_flash"
    GUARDRAIL_DECISION_MODEL: str = "gemini-decision-1"
    GUARDRAIL_DECISION_THRESHOLD: float = 0.7
    GUARDRAIL_TIER2_TIMEOUT_SECONDS: float = 3.0
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMENSION: int = 3072

    # Storage (Anchored to the root storage directory outside apps/api)
    UPLOAD_DIR: str = str(PROJECT_ROOT / "storage" / "uploads")
    PARSED_DIR: str = str(PROJECT_ROOT / "storage" / "parsed")
    MAX_FILE_SIZE_MB: int = 50
    INGESTION_CONCURRENCY: int = 3
    INGESTION_BATCH_SIZE: int = 5
    HYBRID_ROUTING_ENABLED: bool = True
    HYBRID_ROUTER_MAX_DRAWINGS: int = 5
    HYBRID_ROUTER_MIN_TEXT_CHARS: int = 30
    EMBEDDING_BATCH_SIZE: int = 15
    EMBEDDING_MAX_TOKENS_PER_BATCH: int = 8000
    EMBEDDING_TPM_LIMIT: int = 24000
    EMBEDDING_RPM_LIMIT: int = 80
    EMBEDDING_BATCH_DELAY_SECONDS: float = 1.0
    EMBEDDING_MAX_RETRIES: int = 6
    AUTO_RESUME_INGESTION_ON_STARTUP: bool = True

    @field_validator("UPLOAD_DIR", "PARSED_DIR", mode="after")
    @classmethod
    def resolve_storage_path(cls, v: str) -> str:
        path = Path(v)
        if not path.is_absolute():
            return str((PROJECT_ROOT / path).resolve())
        return str(path.resolve())

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
