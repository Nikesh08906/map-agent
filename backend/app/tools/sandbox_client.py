"""Client for the sandbox-runner service. The worker never runs user code itself."""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.tools.base import ToolError


class SandboxRun(BaseModel):
    mode: Literal["execute", "test", "lint"]
    files: dict[str, str]
    entrypoint: str | None = None
    args: list[str] = Field(default_factory=list)
    timeout_s: int = 30


class SandboxResult(BaseModel):
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    killed: bool
    duration_ms: int


class SandboxClient:
    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._settings.sandbox_url and self._settings.sandbox_token)

    async def run(self, job: SandboxRun) -> SandboxResult:
        url, secret = self._settings.sandbox_url, self._settings.sandbox_token
        if not url or not secret:
            raise ToolError("sandbox_unavailable", "No code sandbox is configured.")
        job = job.model_copy(
            update={"timeout_s": min(job.timeout_s, self._settings.sandbox_timeout_seconds)}
        )
        token = secret.get_secret_value()
        async with httpx.AsyncClient(
            base_url=url,
            transport=self._transport,
            timeout=httpx.Timeout(job.timeout_s + 30, connect=5),
            follow_redirects=False,
        ) as client:
            try:
                response = await client.post(
                    "/v1/runs",
                    json={"language": "python", **job.model_dump()},
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError as exc:
                raise ToolError(
                    "sandbox_unavailable",
                    f"The code sandbox could not be reached ({type(exc).__name__}).",
                    retryable=True,
                ) from None
        if response.status_code == 429:
            raise ToolError("sandbox_busy", "The code sandbox is busy.", retryable=True)
        if response.status_code == 422:
            raise ToolError("sandbox_rejected", "The sandbox rejected the job (invalid files).")
        if response.status_code != 200:
            raise ToolError(
                "sandbox_error",
                f"The code sandbox failed (HTTP {response.status_code}).",
                retryable=response.status_code >= 500,
            )
        return SandboxResult.model_validate(response.json())
