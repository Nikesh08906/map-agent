"""Source reading and code tools. Linting, tests and execution only ever run in the sandbox."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.states import FileType, ToolRisk
from app.tools.base import Tool, ToolError, ToolRuntime
from app.tools.sandbox_client import SandboxClient, SandboxResult, SandboxRun
from app.tools.workspace import Workspace

MAX_SOURCE_BYTES = 256 * 1024
_SAFE_PART = re.compile(r"^[A-Za-z0-9_.\-]+$")
TEXT_TYPES = frozenset(
    {FileType.SOURCE_CODE, FileType.TXT, FileType.MARKDOWN, FileType.JSON, FileType.CSV}
)


def check_code_path(path: str) -> str:
    parts = path.split("/")
    if (
        not path
        or len(path) > 200
        or path.startswith("/")
        or len(parts) > 10
        or any(p in ("", ".", "..") or not _SAFE_PART.match(p) for p in parts)
    ):
        raise ValueError(f"unsupported file path {path!r}")
    return path


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadSourceInput(_In):
    file_id: uuid.UUID


class ReadSourceOutput(BaseModel):
    file_id: uuid.UUID
    name: str
    content: str
    file_type: FileType


class ReadSourceTool(Tool[ReadSourceInput, ReadSourceOutput]):
    name: ClassVar[str] = "file.read_source"
    description: ClassVar[str] = "Exact text of a source code or text file (UTF-8, up to 256 KB)."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = ReadSourceInput
    output_model = ReadSourceOutput

    async def run(self, inp: ReadSourceInput, rt: ToolRuntime) -> ReadSourceOutput:
        ws = Workspace(rt)
        file = await ws.input_file(inp.file_id)
        if file.detected_type not in TEXT_TYPES:
            raise ToolError("not_source", f"{file.original_name!r} is not a text file.")
        if file.size_bytes > MAX_SOURCE_BYTES:
            raise ToolError("too_large", f"{file.original_name!r} is larger than 256 KB.")
        path = await ws.download_input(file)
        try:
            content = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError("not_utf8", f"{file.original_name!r} is not UTF-8 text.") from None
        return ReadSourceOutput(
            file_id=file.id, name=file.original_name, content=content, file_type=file.detected_type
        )


class CodeFiles(_In):
    files: dict[str, str] = Field(min_length=1, max_length=200)

    @field_validator("files")
    @classmethod
    def _paths(cls, files: dict[str, str]) -> dict[str, str]:
        total = 0
        for path, content in files.items():
            check_code_path(path)
            total += len(content.encode())
        if total > 1024 * 1024:
            raise ValueError("files total more than 1 MB")
        return files


def _files_summary(files: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "path": p,
            "bytes": len(c.encode()),
            "sha256": hashlib.sha256(c.encode()).hexdigest()[:16],
        }
        for p, c in sorted(files.items())
    ]


class SandboxOutput(BaseModel):
    result: SandboxResult


class LintInput(CodeFiles):
    pass


class LintIssue(BaseModel):
    path: str
    line: int | None
    code: str | None
    message: str


class LintOutput(BaseModel):
    issues: list[LintIssue]
    ran: bool


class LintTool(Tool[LintInput, LintOutput]):
    name: ClassVar[str] = "code.lint"
    description: ClassVar[str] = "Static analysis of Python files with ruff, inside the sandbox."
    risk: ClassVar[ToolRisk] = ToolRisk.COMPUTE  # ruff parses code; it never executes it
    input_model = LintInput
    output_model = LintOutput

    def summarize(self, inp: LintInput) -> dict[str, Any]:
        return {"files": _files_summary(inp.files)}

    async def run(self, inp: LintInput, rt: ToolRuntime) -> LintOutput:
        python = {p: c for p, c in inp.files.items() if p.endswith(".py")}
        if not python:
            return LintOutput(issues=[], ran=False)
        result = await SandboxClient(rt.settings, transport=rt.sandbox_transport).run(
            SandboxRun(mode="lint", files=python)
        )
        if result.exit_code != 0:
            raise ToolError("lint_failed", "The linter could not run.", retryable=result.timed_out)
        try:
            raw = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            raise ToolError("lint_failed", "The linter output could not be read.") from None
        issues = [
            LintIssue(
                path=str(i.get("filename", "")).removeprefix("/work/"),
                line=(i.get("location") or {}).get("row"),
                code=i.get("code"),
                message=str(i.get("message", ""))[:500],
            )
            for i in raw[:500]
        ]
        return LintOutput(issues=issues, ran=True)


class RunTestsInput(CodeFiles):
    targets: list[str] = Field(default_factory=list, max_length=20)
    timeout_s: int = Field(default=60, ge=1, le=300)

    @field_validator("targets")
    @classmethod
    def _targets(cls, targets: list[str]) -> list[str]:
        for t in targets:
            check_code_path(t.split("::", 1)[0])
        return targets


class RunTestsTool(Tool[RunTestsInput, SandboxOutput]):
    name: ClassVar[str] = "code.run_tests"
    description: ClassVar[str] = "Run pytest on the given files in the isolated sandbox."
    risk: ClassVar[ToolRisk] = ToolRisk.CODE_EXECUTION
    requires_approval: ClassVar[bool] = True
    timeout_s: ClassVar[int] = 400
    input_model = RunTestsInput
    output_model = SandboxOutput

    def summarize(self, inp: RunTestsInput) -> dict[str, Any]:
        return {
            "files": _files_summary(inp.files),
            "targets": inp.targets,
            "timeout_s": inp.timeout_s,
        }

    async def run(self, inp: RunTestsInput, rt: ToolRuntime) -> SandboxOutput:
        result = await SandboxClient(rt.settings, transport=rt.sandbox_transport).run(
            SandboxRun(mode="test", files=inp.files, args=inp.targets, timeout_s=inp.timeout_s)
        )
        return SandboxOutput(result=result)


class ExecuteInput(CodeFiles):
    entrypoint: str
    args: list[str] = Field(default_factory=list, max_length=20)
    timeout_s: int = Field(default=30, ge=1, le=300)


class ExecuteTool(Tool[ExecuteInput, SandboxOutput]):
    name: ClassVar[str] = "code.execute"
    description: ClassVar[str] = "Run a Python script in the isolated sandbox (no network)."
    risk: ClassVar[ToolRisk] = ToolRisk.CODE_EXECUTION
    requires_approval: ClassVar[bool] = True
    timeout_s: ClassVar[int] = 400
    input_model = ExecuteInput
    output_model = SandboxOutput

    def summarize(self, inp: ExecuteInput) -> dict[str, Any]:
        return {
            "files": _files_summary(inp.files),
            "entrypoint": inp.entrypoint,
            "args": inp.args,
            "timeout_s": inp.timeout_s,
        }

    async def run(self, inp: ExecuteInput, rt: ToolRuntime) -> SandboxOutput:
        if inp.entrypoint not in inp.files:
            raise ToolError("invalid_input", "The entrypoint must be one of the files.")
        result = await SandboxClient(rt.settings, transport=rt.sandbox_transport).run(
            SandboxRun(
                mode="execute",
                files=inp.files,
                entrypoint=inp.entrypoint,
                args=inp.args,
                timeout_s=inp.timeout_s,
            )
        )
        return SandboxOutput(result=result)
