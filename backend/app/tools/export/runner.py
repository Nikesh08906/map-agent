"""Isolated PDF/DOCX rendering, run by ``render_isolated`` as ``python -I -m`` in a scratch
directory with an empty environment and memory/time limits.

    python -m app.tools.export.runner pdf  <job.json> <out.pdf>
    python -m app.tools.export.runner docx <job.json> <out.docx>

``job.json``: {"document", "charts": {id: {title, svg}}, "domain", "generated_at"}.
WeasyPrint is given a URL fetcher that refuses everything, so a report can never make it
load a file or a URL.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

from app.tools.export.assets import ChartAsset


def _deny(url: str, *args: Any, **kwargs: Any) -> NoReturn:
    raise ValueError(f"External resources are not allowed: {url[:60]}")


def _load(path: Path) -> tuple[dict[str, Any], dict[str, ChartAsset], str | None, datetime]:
    job = json.loads(path.read_text(encoding="utf-8"))
    charts = {
        k: ChartAsset(id=k, title=v.get("title", ""), svg=v["svg"])
        for k, v in job.get("charts", {}).items()
    }
    return job["document"], charts, job.get("domain"), datetime.fromisoformat(job["generated_at"])


def main(argv: list[str]) -> int:
    kind, job_path, out_path = argv[0], Path(argv[1]), Path(argv[2])
    doc, charts, domain, generated = _load(job_path)
    if kind == "pdf":
        from weasyprint import HTML

        from app.tools.export.html import render_report_html

        html = render_report_html(doc, charts, domain=domain, generated_at=generated)
        HTML(string=html, url_fetcher=_deny).write_pdf(out_path)
        return 0
    if kind == "docx":
        from app.tools.export.docx_build import build_docx

        meta = " · ".join(
            x
            for x in (
                domain.replace("_", " ").title() if domain else "",
                f"Generated {generated:%Y-%m-%d %H:%M} UTC",
                "Verified" if doc.get("verified") else "Not verified",
            )
            if x
        )
        out_path.write_bytes(build_docx(doc, charts, meta_line=meta))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
