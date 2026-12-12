from __future__ import annotations

import json
import gzip
import zlib
from pathlib import Path
from typing import Any

from .files import ArtifactReadError, write_text_atomic


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        source = gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else path.open(encoding="utf-8")
        with source:
            for line_no, line in enumerate(source, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ArtifactReadError(
                        f"Malformed JSONL artifact at {path}, line {line_no} "
                        f"(column {exc.colno}): {exc.msg}"
                    ) from exc
                if not isinstance(item, dict):
                    raise ArtifactReadError(
                        f"Malformed JSONL artifact at {path}, line {line_no}: expected a JSON object"
                    )
                items.append(item)
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError, EOFError, zlib.error) as exc:
        raise ArtifactReadError(f"Unable to read JSONL artifact {path}: {exc}") from exc

    return items


def write_jsonl(path: Path, items: list[dict[str, Any]]) -> None:
    options = {"separators": (",", ":")} if path.suffix == ".gz" else {}
    lines = [json.dumps(item, ensure_ascii=False, **options) for item in items]
    write_text_atomic(
        path,
        "\n".join(lines) + ("\n" if lines else ""),
        encoding="utf-8",
    )


def emit_json_line(payload: dict[str, Any]) -> str:
    """One NDJSON line for streamed progress responses."""
    return json.dumps(payload, ensure_ascii=False) + "\n"
