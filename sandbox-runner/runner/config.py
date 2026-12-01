"""Runner settings, from environment variables with the SANDBOX_ prefix."""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunnerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SANDBOX_", extra="ignore")

    # Shared secret the worker must present. Required; the runner refuses to start without it.
    token: SecretStr = Field(min_length=32)
    image: str = "map-sandbox-python:0.1.0"
    # Optional OCI runtime for stronger isolation, e.g. "runsc" (gVisor) where installed.
    runtime: str | None = None
    docker_bin: str = "docker"
    memory_mb: int = Field(default=512, ge=64, le=8192)
    cpus: float = Field(default=1.0, gt=0, le=8)
    pids_limit: int = Field(default=128, ge=16, le=4096)
    work_size_mb: int = Field(default=64, ge=8, le=1024)
    max_timeout_s: int = Field(default=120, ge=5, le=900)
    max_output_bytes: int = Field(default=64 * 1024, ge=1024, le=4 * 1024 * 1024)
    max_concurrent_runs: int = Field(default=4, ge=1, le=64)
