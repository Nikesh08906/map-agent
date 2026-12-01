"""Application settings. All configuration comes from environment variables (prefix ``MAP_``).

Secrets are never hard-coded; see ``.env.example`` at the repository root.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


# backend/app/core/config.py -> repository root. In the container image this resolves to a
# path that does not exist, which pydantic-settings ignores.
_REPO_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAP_",
        # The repository-root .env (as documented), then one in the working directory.
        env_file=(_REPO_ENV, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.DEVELOPMENT
    app_name: str = "MAP"
    log_level: str = "INFO"
    log_json: bool = True

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+asyncpg://map:map@localhost:5432/map"),
        description="SQLAlchemy async URL. Use the session/direct connection on Supabase.",
    )
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=5, ge=0, le=50)
    # Required when connecting through a transaction-mode pooler (e.g. Supabase port 6543).
    database_disable_statement_cache: bool = False

    cors_allow_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    # --- Authentication ---
    # Signs access tokens (HS256). Must be a random 32+ character value in production.
    jwt_secret: SecretStr = SecretStr("dev-only-insecure-secret-change-me")
    jwt_issuer: str = "map-api"
    jwt_audience: str = "map-web"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    refresh_token_ttl_days: int = Field(default=14, ge=1, le=90)
    refresh_cookie_name: str = "map_refresh"
    refresh_cookie_secure: bool = True  # browsers accept Secure cookies on http://localhost
    password_min_length: int = Field(default=12, ge=8)

    # --- Object storage ---
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_root: str = "./var/storage"
    s3_bucket: str = "map-private"
    s3_endpoint_url: str | None = None  # e.g. https://<project>.supabase.co/storage/v1/s3
    s3_region: str = "us-east-1"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None

    # --- Uploads ---
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    max_json_body_bytes: int = Field(default=1024 * 1024, ge=1024)
    user_storage_quota_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1024)
    zip_max_entries: int = 500
    zip_max_total_uncompressed_bytes: int = 200 * 1024 * 1024
    zip_max_entry_bytes: int = 50 * 1024 * 1024
    zip_max_compression_ratio: int = 100
    unlinked_upload_retention_days: int = 7

    # --- File processing ---
    parser_timeout_seconds: int = Field(default=60, ge=5)
    parser_memory_limit_mb: int = Field(default=1024, ge=128)
    extracted_text_max_chars: int = 5_000_000
    file_processing_max_attempts: int = 3
    # Steps one workflow worker runs at the same time.
    workflow_worker_concurrency: int = Field(default=4, ge=1, le=32)

    # --- Malware scanning (optional ClamAV clamd) ---
    clamav_host: str | None = None
    clamav_port: int = 3310

    # --- AI providers (keys come from the environment only, never the database) ---
    gemini_api_key: SecretStr | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com"
    groq_api_key: SecretStr | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    openrouter_api_key: SecretStr | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    mistral_api_key: SecretStr | None = None
    mistral_base_url: str = "https://api.mistral.ai/v1"
    # The deterministic mock provider is only available when explicitly enabled (tests, demos).
    llm_mock_enabled: bool = False
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    llm_max_attempts: int = Field(default=3, ge=1, le=10)  # per model, before falling back
    llm_backoff_base_seconds: float = Field(default=0.5, ge=0)
    llm_backoff_max_seconds: float = Field(default=20.0, ge=0)
    llm_max_retry_after_seconds: float = Field(default=30.0, ge=0)  # longer → try next model
    # Ordered fallback chains, "PROVIDER:model". "default" applies to roles without an entry.
    # Model names are configuration: check them against each provider's current model list.
    llm_routes: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "default": ["GEMINI:gemini-2.5-flash", "GROQ:llama-3.3-70b-versatile"],
        }
    )
    # Optional per-model metadata, keyed "PROVIDER:model": input_cost_per_mtok,
    # output_cost_per_mtok (USD), context_window, supports_json_schema. No prices are assumed:
    # without them, cost is recorded as unknown and cost budgets can't be enforced.
    llm_models: dict[str, dict[str, float | int | bool]] = Field(default_factory=dict)
    # Per-workflow budget defaults (Phase 7 applies them per workflow).
    budget_max_tokens: int = Field(default=400_000, ge=1000)
    budget_max_cost_usd: float | None = Field(default=None, ge=0)
    budget_max_seconds: int = Field(default=1800, ge=10)

    # --- Code sandbox (sandbox-runner service). Unset = code tools report "unavailable". ---
    sandbox_url: str | None = None  # e.g. http://sandbox-runner:8080 (private network only)
    sandbox_token: SecretStr | None = None
    sandbox_timeout_seconds: int = Field(default=60, ge=1, le=900)

    # --- Web research. No key = the Research Agent and web.search report "unavailable". ---
    search_provider: Literal["brave", "tavily"] | None = None
    search_api_key: SecretStr | None = None
    web_fetch_max_bytes: int = Field(default=2_000_000, ge=10_000, le=20_000_000)
    web_fetch_timeout_seconds: int = Field(default=15, ge=1, le=120)
    web_user_agent: str = "MAP-research/0.1 (+https://github.com/Nikesh08906/map-agent)"

    # --- Rate limits (per API process; see docs/security for multi-instance notes) ---
    login_max_failures: int = 5
    login_failure_window_seconds: int = 900
    auth_requests_per_minute_per_ip: int = 30

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator(
        "s3_endpoint_url",
        "clamav_host",
        "s3_access_key_id",
        "s3_secret_access_key",
        "gemini_api_key",
        "groq_api_key",
        "openrouter_api_key",
        "mistral_api_key",
        "sandbox_url",
        "sandbox_token",
        "search_provider",
        "search_api_key",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: PostgresDsn) -> PostgresDsn:
        if value.scheme != "postgresql+asyncpg":
            raise ValueError("database_url must use the postgresql+asyncpg:// scheme")
        return value

    def validate_for_production(self) -> None:
        """Fail fast on unsafe configuration outside development and tests."""
        if self.environment is not Environment.PRODUCTION:
            return
        secret = self.jwt_secret.get_secret_value()
        if secret.startswith("dev-only") or len(secret) < 32:
            raise ValueError("MAP_JWT_SECRET must be set to a random value of 32+ characters")
        if any(origin == "*" for origin in self.cors_allow_origins):
            raise ValueError("Wildcard CORS origins are not allowed in production")
        if self.storage_backend == "s3" and not (
            self.s3_access_key_id and self.s3_secret_access_key
        ):
            raise ValueError("MAP_S3_ACCESS_KEY_ID and MAP_S3_SECRET_ACCESS_KEY are required")
        if self.llm_mock_enabled:
            raise ValueError("MAP_LLM_MOCK_ENABLED must not be set in production")
        if self.sandbox_url and not self.sandbox_token:
            raise ValueError("MAP_SANDBOX_TOKEN is required when MAP_SANDBOX_URL is set")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_for_production()
    return settings
