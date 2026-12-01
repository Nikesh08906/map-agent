"""Run the isolated renderer and return the file bytes."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from app.tools.export.assets import ChartAsset
from app.tools.isolation import run_isolated


class RenderError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


async def render_isolated(
    kind: Literal["pdf", "docx"],
    document: dict[str, Any],
    charts: dict[str, ChartAsset],
    *,
    domain: str | None,
    generated_at: datetime,
    scratch_root: Path,
    timeout_s: int = 90,
    memory_mb: int = 768,
) -> bytes:
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix=f"export-{kind}-") as tmp:
        work = Path(tmp)
        job = work / "job.json"
        job.write_text(
            json.dumps(
                {
                    "document": document,
                    "charts": {k: {"title": c.title, "svg": c.svg} for k, c in charts.items()},
                    "domain": domain,
                    "generated_at": generated_at.isoformat(),
                }
            ),
            encoding="utf-8",
        )
        out = work / f"out.{kind}"
        outcome = await run_isolated(
            "app.tools.export.runner",
            [kind, str(job), str(out)],
            workdir=work,
            timeout_s=timeout_s,
            memory_mb=memory_mb,
            max_file_mb=64,
        )
        if outcome.timed_out:
            raise RenderError("timeout", f"Rendering the {kind.upper()} took too long.")
        if outcome.over_memory:
            raise RenderError("too_large", f"The {kind.upper()} needed too much memory.")
        if outcome.returncode != 0 or not out.exists():
            raise RenderError(
                "failed", f"Rendering the {kind.upper()} failed: {outcome.stderr_tail[-300:]}"
            )
        return out.read_bytes()
