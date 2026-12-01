"""Request validation and the container command line (no Docker needed)."""

from __future__ import annotations

import io
import tarfile

import httpx
import pytest
from pydantic import ValidationError

from runner.app import create_app
from runner.config import RunnerSettings
from runner.docker_exec import build_tar, docker_args
from runner.models import RunRequest

TOKEN = "t" * 40


def settings(**kw: object) -> RunnerSettings:
    return RunnerSettings(token=TOKEN, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "path",
    ["/etc/passwd", "../x.py", "a/../../x.py", "a//b.py", "./a.py", "a\\b.py", "sp ace.py", ""],
)
def test_unsafe_paths_rejected(path: str) -> None:
    with pytest.raises(ValidationError):
        RunRequest(mode="lint", files={path: "x"})


def test_size_limits() -> None:
    with pytest.raises(ValidationError):
        RunRequest(mode="lint", files={"a.py": "x" * (256 * 1024 + 1)})
    with pytest.raises(ValidationError):
        RunRequest(mode="lint", files={f"f{i}.py": "x" * 200_000 for i in range(6)})


def test_mode_rules() -> None:
    with pytest.raises(ValidationError):
        RunRequest(mode="execute", files={"a.py": ""})  # no entrypoint
    with pytest.raises(ValidationError):
        RunRequest(mode="execute", files={"a.py": ""}, entrypoint="b.py")
    with pytest.raises(ValidationError):
        RunRequest(mode="test", files={"t.py": ""}, args=["--import-mode=x"])
    with pytest.raises(ValidationError):
        RunRequest(mode="lint", files={"a.py": ""}, args=["x"])
    RunRequest(mode="test", files={"tests/test_a.py": ""}, args=["tests/test_a.py"])


def test_docker_command_has_every_restriction() -> None:
    req = RunRequest(mode="execute", files={"main.py": "print(1)"}, entrypoint="main.py")
    args = docker_args(settings(runtime="runsc"), req, "map-run-x")
    joined = " ".join(args)
    for flag in (
        "--network none",
        "--read-only",
        "--user 65534:65534",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--memory 512m",
        "--memory-swap 512m",
        "--pids-limit 128",
        "--runtime runsc",
        "--rm",
    ):
        assert flag in joined
    assert "-v" not in args and "--volume" not in args and "--privileged" not in args
    assert args[-2:] == ["execute", "main.py"]


def test_tar_layout() -> None:
    data = build_tar({"pkg/mod.py": "x = 1", "main.py": "import pkg.mod"})
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        names = tar.getnames()
        assert names == ["main.py", "pkg", "pkg/mod.py"]
        assert all(m.uid == 0 and not m.issym() for m in tar.getmembers())


async def test_api_requires_token() -> None:
    app = create_app(settings())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://runner") as client:
        body = {"mode": "lint", "files": {"a.py": "x=1"}}
        assert (await client.post("/v1/runs", json=body)).status_code == 401
        r = await client.post("/v1/runs", json=body, headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401
        assert (await client.get("/health")).json() == {"status": "ok"}


def test_token_is_required() -> None:
    with pytest.raises(ValidationError):
        RunnerSettings(token="short")  # type: ignore[arg-type]
