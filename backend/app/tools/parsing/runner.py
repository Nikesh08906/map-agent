"""Subprocess entry point: ``python -I -m app.tools.parsing.runner TYPE NAME IN OUT MAXCHARS``.

Writes ``{"ok": true, "result": {...}}`` or ``{"ok": false, "code": ..., "message": ...}``
to OUT. Runs under the resource limits applied by ``sandbox.run_parser``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.core.states import FileType
from app.tools.parsing.parsers import ParseError, parse


def main(argv: list[str]) -> int:
    file_type, name, source, output, max_chars = argv
    out = Path(output)
    try:
        result = parse(Path(source), FileType(file_type), name, int(max_chars))
        out.write_text(json.dumps({"ok": True, "result": result.to_json()}), encoding="utf-8")
    except ParseError as exc:
        out.write_text(
            json.dumps({"ok": False, "code": exc.code, "message": exc.message}), encoding="utf-8"
        )
    except MemoryError:
        out.write_text(
            json.dumps(
                {
                    "ok": False,
                    "code": "too_complex",
                    "message": "The file needs too much memory to process.",
                }
            ),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
