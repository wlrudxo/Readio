from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from ..ui_error import UiError
from ..utils.files import file_stat_signature
from .project_service import get_book_paths
from .timeline_storage_service import read_timeline_file


TIMELINE_CACHE_MAX_BOOKS = 4
TimelineIndex = dict[str, dict[str, Any]]
_timeline_cache: OrderedDict[str, tuple[tuple[int, int] | None, dict[str, Any], TimelineIndex]] = OrderedDict()
_timeline_cache_lock = threading.RLock()


def timeline_merge_key(item: dict[str, Any]) -> str:
    return f"uid:{item['segment_uid']}"


def _load_timeline(book_id: str) -> tuple[dict[str, Any], TimelineIndex]:
    paths = get_book_paths(book_id)
    if not paths.book_json.is_file():
        raise UiError(404, f"Book not found: {book_id}", "errors.bookMissing", book_id)
    path = paths.timeline_json
    cache_key = str(path)
    signature = file_stat_signature(path)
    with _timeline_cache_lock:
        cached = _timeline_cache.get(cache_key)
        if cached is not None and cached[0] == signature:
            _timeline_cache.move_to_end(cache_key)
            return cached[1], cached[2]
    payload = read_timeline_file(path)
    unresolved_items = payload.get("unresolved_items", [])
    timeline = {
        "items": payload["items"],
        "unresolved_items": unresolved_items,
        "unresolved_count": len(unresolved_items),
    }
    index = {item["segment_uid"]: item for item in timeline["items"]}
    with _timeline_cache_lock:
        _timeline_cache[cache_key] = (signature, timeline, index)
        _timeline_cache.move_to_end(cache_key)
        while len(_timeline_cache) > TIMELINE_CACHE_MAX_BOOKS:
            _timeline_cache.popitem(last=False)
    return timeline, index


def get_timeline(book_id: str) -> dict[str, Any]:
    return dict(_load_timeline(book_id)[0])


def get_timeline_uid_index(book_id: str) -> TimelineIndex:
    return _load_timeline(book_id)[1]


def get_generated_segment_keys(book_id: str) -> set[str]:
    return {timeline_merge_key(item) for item in get_timeline(book_id)["items"]}


def merge_timeline_entries(current_timeline: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Replace entries by segment UID and return a payload for write_timeline_file."""
    merged = {timeline_merge_key(item): item for item in current_timeline["items"]}
    for entry in entries:
        key = timeline_merge_key(entry)
        previous = dict(merged.get(key, {}))
        # These artifacts describe only the audio from the latest generation.
        previous.pop("synthesis_group", None)
        previous.pop("inline_tag_snapshot", None)
        merged[key] = {**previous, **entry, "segment_no": int(entry["segment_no"])}
    payload: dict[str, Any] = {"items": sorted(merged.values(), key=lambda item: int(item["segment_no"]))}
    if current_timeline["unresolved_items"]:
        payload["unresolved_items"] = current_timeline["unresolved_items"]
    return payload
