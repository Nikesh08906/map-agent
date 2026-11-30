"""Run requests and results. Everything a job can do is expressed here; there is no free-form
command line."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FILES = 200
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
_SAFE_PART = re.compile(r"^[A-Za-z0-9_.\-]+$")


def check_path(path: str) -> str:
    if not path or len(path) > 200 or "\\" in path or "\0" in path:
        raise ValueError(f"invalid path {path!r}")
    parts = path.split("/")  # not PurePosixPath: it silently normalises "a//b" and "./a"
    if path.startswith("/") or any(part in ("..", ".", "") for part in parts):
        raise ValueError(f"path must be relative and normalised: {path!r}")
    if not all(_SAFE_PART.match(part) for part in parts) or len(parts) > 10:
        raise ValueError(f"path has unsupported characters or depth: {path!r}")
    return path


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["python"] = "python"
    mode: Literal["execute", "test", "lint"]
    files: dict[str, str] = Field(min_length=1, max_length=MAX_FILES)
    entrypoint: str | None = None  # execute: the script to run
    args: list[str] = Field(default_factory=list, max_length=20)
    timeout_s: int = Field(default=30, ge=1, le=900)

    @field_validator("files")
    @classmethod
    def _files(cls, files: dict[str, str]) -> dict[str, str]:
        total = 0
        for path, content in files.items():
            check_path(path)
            size = len(content.encode())
            if size > MAX_FILE_BYTES:
                raise ValueError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
            total += size
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"files total more than {MAX_TOTAL_BYTES} bytes")
        return files

    @field_validator("args")
    @classmethod
    def _args(cls, args: list[str]) -> list[str]:
        for a in args:
            if len(a) > 200 or "\0" in a:
                raise ValueError("argument too long or contains NUL")
        return args

    @model_validator(mode="after")
    def _entrypoint(self) -> RunRequest:
        if self.mode == "execute":
            if self.entrypoint is None:
                raise ValueError("execute needs an entrypoint")
            check_path(self.entrypoint)
            if self.entrypoint not in self.files or not self.entrypoint.endswith(".py"):
                raise ValueError("entrypoint must be one of the files and end in .py")
        elif self.entrypoint is not None:
            raise ValueError("entrypoint is only used with mode=execute")
        if self.mode == "lint" and self.args:
            raise ValueError("lint takes no arguments")
        if self.mode == "test":
            for a in self.args:  # test selection only: file paths or node ids, no options
                if a.startswith("-"):
                    raise ValueError("pytest options are not allowed")
        return self


class RunResult(BaseModel):
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    killed: bool  # ended by a limit (memory, time, pids) rather than exiting
    duration_ms: int
