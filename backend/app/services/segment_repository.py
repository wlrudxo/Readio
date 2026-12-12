from __future__ import annotations

from typing import Any

from .project_snapshot_service import require_current_project_snapshot
from .text_segmentation_service import is_scene_break_text


def require_v2_segments(book_id: str) -> list[dict[str, Any]]:
    snapshot = require_current_project_snapshot(book_id)
    return snapshot["segments"]


def require_text_segments(
    book_id: str,
    *,
    include_scene_breaks: bool = True,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in require_v2_segments(book_id):
        if item.get("content_kind") != "text" or item.get("segment_no") is None:
            continue
        if not include_scene_breaks and (
            item.get("text_kind") == "scene_break"
            or is_scene_break_text(str(item.get("text") or ""))
        ):
            continue
        items.append({**item, "segment_no": int(item["segment_no"])})
    return items
