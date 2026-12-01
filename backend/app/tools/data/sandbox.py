"""Run a data operation in the isolated runner process."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from app.observability.logging import get_logger
from app.tools.isolation import run_isolated

log = get_logger("app.tools.data")


class DataRunError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def run_data_op(
    op: str,
    source: Path,
    *,
    spec: dict[str, Any] | None = None,
    file_type: str | None = None,
    output: Path | None = None,
    timeout_s: int,
    memory_mb: int,
) -> dict[str, Any]:
    """Returns the op's JSON result; writes a Parquet dataset to ``output`` for load/clean.
    ``source`` must be an absolute path (the runner works in its own directory)."""
    if not source.is_absolute():
        raise ValueError("source must be an absolute path")
    with tempfile.TemporaryDirectory(prefix="map-data-") as tmp:
        work = Path(tmp)
        request = {
            "op": op,
            "spec": spec or {},
            "input": str(source),  # callers pass absolute scratch paths
            "file_type": file_type,
            "output": str(work / "out.parquet") if output is not None else None,
        }
        (work / "request.json").write_text(json.dumps(request), encoding="utf-8")
        response = work / "response.json"
        outcome = await run_isolated(
            "app.tools.data.runner",
            [str(work / "request.json"), str(response)],
            workdir=work,
            timeout_s=timeout_s,
            memory_mb=memory_mb,
        )
        if outcome.timed_out:
            raise DataRunError("timeout", "The data operation took too long.")
        if not response.exists():
            log.warning(
                "data.op_failed",
                op=op,
                returncode=outcome.returncode,
                stderr_tail=outcome.stderr_tail[-800:],
            )
            code = "too_large" if outcome.hit_limit else "crashed"
            raise DataRunError(code, "The data operation could not be completed safely.")
        payload = json.loads(response.read_text(encoding="utf-8"))
        if not payload["ok"]:
            raise DataRunError(payload["code"], payload["message"])
        if output is not None:
            shutil.move(work / "out.parquet", output)
        result: dict[str, Any] = payload["result"]
        return result
