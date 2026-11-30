"""Application settings. All configuration comes from environment variables (prefix ``MAP_``).

Secrets are never hard-coded; see ``.env.example`` at the repository root.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAP_",
        env_file=".env",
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

    # Used to sign access tokens from Phase 3 on. Must be set explicitly in production.
    jwt_secret: SecretStr = SecretStr("dev-only-insecure-secret-change-me")

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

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


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_for_production()
    return settings
