"""Portable publication ledger and a separate, version-bound PC-local locator."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils.files import read_json, write_json, write_text_atomic
from ..config import DATA_DIR


def distribution_version(book_id: str) -> int:
    catalog = read_json(DATA_DIR / "readio_library" / "catalog.json", default={"schema_version": 1, "books": []})
    if catalog["schema_version"] != 1:
        raise ValueError(f"Unsupported Readio catalog schema: {catalog['schema_version']}")
    return next((book["package_version"] for book in catalog["books"] if book["book_id"] == book_id), 0)


def export_location_path(paths: Any) -> Path:
    return paths.workspace_dir / "package_export_location.json"


def read_export_history(paths: Any) -> dict:
    history = read_json(paths.metadata_dir / "package_exports.json",
                        default={"schema_version": 3, "version": 0, "chapter_uids": []})
    location = read_json(export_location_path(paths), default={})
    # A locator only belongs to the exact publication version it was written with.
    if location.get("version") == history["version"] and location.get("archive"):
        return {**history, "archive": location["archive"]}
    return history


def write_export_history(paths: Any, history: dict, archive: str | None) -> None:
    portable = {"schema_version": 3, "version": history["version"], "chapter_uids": history["chapter_uids"]}
    # Commit the locator first so a crash cannot pair a new ledger with an old path.
    if archive:
        write_json(export_location_path(paths), {"version": portable["version"], "archive": archive})
    write_text_atomic(paths.metadata_dir / "package_exports.json",
                      json.dumps(portable, ensure_ascii=False, separators=(",", ":")) + "\n")
