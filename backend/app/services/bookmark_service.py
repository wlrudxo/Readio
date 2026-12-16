"""Bookmarks and scraps are shared listening records (desktop Studio, packages, Readio), keyed by segment UID.

A bookmark marks a listening position (the player's bookmark button); a scrap keeps a sentence with a
category and note (the sentence menu). Value shapes match Readio's records.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from ..config import PROJECTS_DIR

from ..services.project_snapshot_service import require_current_project_snapshot
from ..services.reader_navigation_service import build_segment_uid_index
from ..services.segment_service import flatten_v2_segment_items
from . import listening_library_service as listening_library


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_optional_string(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def _build_resolved_location(
    item: dict[str, Any],
    segment_uid_index: dict[str, Any],
) -> dict[str, Any]:
    segment_uid = str(item.get("segment_uid") or "").strip()
    indexed = segment_uid_index.get(segment_uid)
    if not isinstance(indexed, dict):
        return {
            "stale": True,
            "reason": "segment_uid_unresolved",
            "path": None,
            "segment_no": None,
            "segment_uid": segment_uid or None,
            "block_index": None,
        }

    return {
        "stale": False,
        "reason": None,
        "path": indexed.get("path"),
        "segment_no": indexed.get("segmentNo"),
        "segment_uid": segment_uid,
        "block_index": indexed.get("blockIndex"),
    }


def _percent_for_segment(segment_no: int | None, start_segment_no: int | None, end_segment_no: int | None) -> float | None:
    if segment_no is None or start_segment_no is None or end_segment_no is None or end_segment_no < start_segment_no:
        return None
    effective_segment_no = min(max(int(segment_no), int(start_segment_no)), int(end_segment_no))
    total = int(end_segment_no) - int(start_segment_no) + 1
    if total <= 0:
        return None
    return round(((effective_segment_no - int(start_segment_no) + 1) / total) * 100, 2)


def _build_bookmark_metadata_index(segments: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    segments = [
        item
        for item in segments
        if isinstance(item, dict)
        and str(item.get("segment_uid") or "").strip()
        and item.get("segment_no") is not None
        and item.get("text_kind") != "scene_break"
    ]
    if not segments:
        return {}

    segment_nos = [int(item["segment_no"]) for item in segments]
    document_start = min(segment_nos)
    document_end = max(segment_nos)
    chapter_ranges: dict[str, dict[str, Any]] = {}
    for item in segments:
        chapter_key = str(item.get("chapter_uid") or item.get("chapter_href") or item.get("chapter_title") or "")
        if not chapter_key:
            continue
        segment_no = int(item["segment_no"])
        chapter_range = chapter_ranges.setdefault(
            chapter_key,
            {
                "title": _normalize_optional_string(item.get("chapter_title")),
                "start": segment_no,
                "end": segment_no,
            },
        )
        chapter_range["start"] = min(int(chapter_range["start"]), segment_no)
        chapter_range["end"] = max(int(chapter_range["end"]), segment_no)
        if not chapter_range.get("title"):
            chapter_range["title"] = _normalize_optional_string(item.get("chapter_title"))

    display_index: dict[str, dict[str, Any]] = {}
    for item in segments:
        segment_uid = str(item.get("segment_uid") or "").strip()
        segment_no = int(item["segment_no"])
        chapter_key = str(item.get("chapter_uid") or item.get("chapter_href") or item.get("chapter_title") or "")
        chapter_range = chapter_ranges.get(chapter_key, {})
        display_index[segment_uid] = {
            "chapter_title": chapter_range.get("title") or _normalize_optional_string(item.get("chapter_title")),
            "chapter_percent": _percent_for_segment(segment_no, chapter_range.get("start"), chapter_range.get("end")),
            "document_percent": _percent_for_segment(segment_no, document_start, document_end),
        }
    return display_index


def _segment_index(book_id: str) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    if listening_library.is_package_entry(book_id):
        from .audiobook_package_service import get_package_reader
        manifest = listening_library.get_package_manifest(book_id)
        segments = [
            {**item, "chapter_uid": chapter["chapter_uid"], "chapter_title": chapter["chapter_title"]}
            for chapter in manifest["chapters"] for item in chapter["items"]
        ]
        return get_package_reader(book_id)["segment_uid_index"], _build_bookmark_metadata_index(segments)
    segments = flatten_v2_segment_items(require_current_project_snapshot(book_id)["segments"])
    return build_segment_uid_index(segments), _build_bookmark_metadata_index(segments)


def get_marks(book_id: str, kind: str) -> dict[str, Any]:
    records = listening_library.get_records(listening_library.state_book_id(book_id), kind)
    uid_index, metadata = _segment_index(book_id)
    items = [
        {**metadata.get(record["segment_uid"], {}), **record,
         "resolved_location": _build_resolved_location(record, uid_index)}
        for record in records
    ]
    items.sort(key=lambda item: (item["resolved_location"]["segment_no"] is None,
                                 item["resolved_location"]["segment_no"] or 0, item["created_at"]))
    return {"items": items}


def _find_by_segment(state_id: str, kind: str, segment_uid: str) -> dict[str, Any] | None:
    return next((record for record in listening_library.get_records(state_id, kind)
                 if record["segment_uid"] == segment_uid), None)


def add_bookmark(book_id: str, data: dict[str, Any]) -> dict[str, Any]:
    state_id = listening_library.state_book_id(book_id)
    existing = _find_by_segment(state_id, "bookmark", data["segment_uid"])
    bookmark_id = existing["id"] if existing else uuid4().hex
    if existing is None:
        listening_library.put_record(state_id, "bookmark", bookmark_id, {
            "id": bookmark_id, "segment_uid": data["segment_uid"], "offset_ms": data["offset_ms"],
            "text": data["text"], "note": "", "created_at": _now_iso(),
        })
    items = get_marks(book_id, "bookmark")["items"]
    return {"item": next(item for item in items if item["id"] == bookmark_id), "items": items}


def save_scrap(book_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Scraps one sentence, or updates its category and note when it is already scrapped."""
    state_id = listening_library.state_book_id(book_id)
    existing = _find_by_segment(state_id, "scrap", data["segment_uid"])
    if existing is None:
        chapter_title = _segment_index(book_id)[1].get(data["segment_uid"], {}).get("chapter_title") or ""
        scrap_id = uuid4().hex
        listening_library.put_record(state_id, "scrap", scrap_id, {
            "id": scrap_id, "segment_uid": data["segment_uid"], "text": data.get("text") or "",
            "chapter_title": chapter_title, "created_at": _now_iso(),
            "category": data.get("category", "UNKNOWN"), "note": data.get("note", ""),
        })
    else:
        scrap_id = existing["id"]
        changes = {key: data[key] for key in ("category", "note") if key in data}
        listening_library.update_mark(state_id, "scrap", scrap_id, changes)
    items = get_marks(book_id, "scrap")["items"]
    return {"item": next(item for item in items if item["id"] == scrap_id), "items": items}


def update_scrap(book_id: str, scrap_id: str, category: str, note: str) -> dict[str, Any]:
    state_id = listening_library.state_book_id(book_id)
    listening_library.update_mark(state_id, "scrap", scrap_id, {"category": category, "note": note})
    return get_marks(book_id, "scrap")


def delete_mark(book_id: str, kind: str, record_id: str) -> dict[str, Any]:
    state_id = listening_library.state_book_id(book_id)
    listening_library.update_mark(state_id, kind, record_id, {}, deleted=True)
    return get_marks(book_id, kind)


def book_entry(book_id: str, installed: set[str]) -> str | None:
    """This PC's entry for a shared book id: the installed package, else the Studio project, else None."""
    if book_id in installed:
        return f"{listening_library.PACKAGE_PREFIX}{book_id}"
    return book_id if (PROJECTS_DIR / book_id).is_dir() else None


def position_labels(entry_id: str, position: dict[str, Any], field: str) -> dict:
    """Preserve the existing position text for clients that do not translate it."""
    uid_index, metadata = _segment_index(entry_id)
    uid = position["segment_uid"]
    indexed = uid_index.get(uid)
    if indexed is None:
        return {field: "이 버전에 없는 문장", f"{field}_ui": {"code": "position.missing"}}
    number = indexed["segmentNo"]
    if uid not in metadata:
        return {field: f"세그먼트 {number}", f"{field}_ui": {"code": "tocSidebar.segmentNumber", "params": [number]}}
    percent = f"{metadata[uid]['document_percent']:.1f}"
    return {field: f"{percent}% · 세그먼트 {number}",
            f"{field}_ui": {"code": "position.percent", "params": [percent, number]}}
