from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Environment, Settings


def make(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[arg-type]


def test_cors_origins_accept_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAP_CORS_ALLOW_ORIGINS", "https://a.example, https://b.example")
    assert make().cors_allow_origins == ["https://a.example", "https://b.example"]


def test_database_url_must_be_asyncpg() -> None:
    with pytest.raises(ValidationError):
        make(database_url="postgresql://u:p@localhost/db")


def test_production_rejects_default_jwt_secret() -> None:
    settings = make(environment=Environment.PRODUCTION)
    with pytest.raises(ValueError, match="MAP_JWT_SECRET"):
        settings.validate_for_production()


def test_production_rejects_wildcard_cors() -> None:
    settings = make(
        environment=Environment.PRODUCTION, jwt_secret=SecretStr("x" * 40), cors_allow_origins=["*"]
    )
    with pytest.raises(ValueError, match="CORS"):
        settings.validate_for_production()


def test_production_accepts_safe_config() -> None:
    make(
        environment=Environment.PRODUCTION,
        jwt_secret=SecretStr("x" * 40),
        cors_allow_origins=["https://map.example"],
    ).validate_for_production()


def test_blank_optional_env_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAP_S3_ENDPOINT_URL", "")
    monkeypatch.setenv("MAP_CLAMAV_HOST", " ")
    monkeypatch.setenv("MAP_S3_ACCESS_KEY_ID", "")
    settings = make()
    assert settings.s3_endpoint_url is None
    assert settings.clamav_host is None
    assert settings.s3_access_key_id is None


def test_production_s3_requires_credentials() -> None:
    settings = make(
        environment=Environment.PRODUCTION,
        jwt_secret=SecretStr("x" * 40),
        cors_allow_origins=["https://map.example"],
        storage_backend="s3",
    )
    with pytest.raises(ValueError, match="S3"):
        settings.validate_for_production()


def test_invalid_llm_routes_fail_at_startup() -> None:
    from app.main import create_app

    bad = Settings(
        environment=Environment.TEST,
        llm_routes={"default": ["NOPE:model"]},
        _env_file=None,  # type: ignore[call-arg]
    )
    with pytest.raises(ValueError, match="unknown provider"):
        create_app(bad)
