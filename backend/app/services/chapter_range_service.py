from __future__ import annotations

from typing import Any

from ..ui_error import UiError
from .segment_service import get_segments_status_index
from .segment_status_service import REGEN_STATUS_CATEGORIES


def require_chapter_uid(item: dict[str, Any]) -> str:
    uid = item.get("chapter_uid")
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError(f"Missing chapter_uid; rebuild document-v2: segment={item.get('segment_no')}")
    return uid.strip()


def get_chapter_segment_ranges(book_id: str) -> list[dict[str, Any]]:
    return build_chapter_segment_ranges(get_segments_status_index(book_id))


def build_chapter_segment_ranges(status_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranges_by_uid: dict[str, dict[str, Any]] = {}
    for item in status_items:
        segment_no = int(item["segment_no"])
        chapter_uid = require_chapter_uid(item)
        chapter = ranges_by_uid.setdefault(
            chapter_uid,
            {
                "chapter_uid": chapter_uid,
                "chapter_index": item.get("chapter_index"),
                "chapter_title": item.get("chapter_title") or "본문",
                "chapter_href": item.get("chapter_href"),
                "start_segment_no": segment_no,
                "end_segment_no": segment_no,
                "segment_count": 0,
                "skip_tts_count": 0,
                "audio_required_count": 0,
                "generated_audio_count": 0,
                "missing_audio_count": 0,
                "blocked_count": 0,
                "needs_regen_count": 0,
                "settings_changed_count": 0,
                "export_ready": True,
                "export_block_reason": None,
            },
        )
        chapter["start_segment_no"] = min(int(chapter["start_segment_no"]), segment_no)
        chapter["end_segment_no"] = max(int(chapter["end_segment_no"]), segment_no)
        chapter["segment_count"] = int(chapter["segment_count"]) + 1
        skip_tts = bool(item.get("skip_tts", False))
        has_audio = bool(item.get("has_segment_audio", False))
        if skip_tts:
            chapter["skip_tts_count"] = int(chapter["skip_tts_count"]) + 1
        else:
            chapter["audio_required_count"] = int(chapter["audio_required_count"]) + 1
            if has_audio:
                chapter["generated_audio_count"] = int(chapter["generated_audio_count"]) + 1
            else:
                chapter["missing_audio_count"] = int(chapter["missing_audio_count"]) + 1
        if not skip_tts and item.get("generation_block_reason"):
            chapter["blocked_count"] = int(chapter["blocked_count"]) + 1
        if item.get("status_category") in REGEN_STATUS_CATEGORIES:
            chapter["needs_regen_count"] = int(chapter["needs_regen_count"]) + 1
        if str(item.get("status_category") or "") == "settings_changed":
            chapter["settings_changed_count"] = int(chapter["settings_changed_count"]) + 1

    for chapter in ranges_by_uid.values():
        missing_audio_count = int(chapter["missing_audio_count"])
        blocked_count = int(chapter["blocked_count"])
        audio_required_count = int(chapter["audio_required_count"])
        chapter["export_ready"] = audio_required_count > 0 and missing_audio_count == 0 and blocked_count == 0
        if audio_required_count <= 0:
            chapter["export_block_reason"] = "no_spoken_segments"
        elif blocked_count > 0:
            chapter["export_block_reason"] = "blocked_segments"
        elif missing_audio_count > 0:
            chapter["export_block_reason"] = "missing_audio"

    return sorted(
        ranges_by_uid.values(),
        key=lambda item: (
            int(item["start_segment_no"]),
            str(item.get("chapter_uid") or ""),
        ),
    )


def resolve_chapter_segment_range(book_id: str, chapter_uid: str | None) -> dict[str, Any] | None:
    normalized_uid = str(chapter_uid or "").strip()
    if not normalized_uid:
        return None
    for chapter in get_chapter_segment_ranges(book_id):
        if str(chapter.get("chapter_uid") or "") == normalized_uid:
            return chapter
    raise UiError(404, f"Chapter not found: {normalized_uid}", "errors.chapterMissing", normalized_uid)


def resolve_effective_segment_range(
    book_id: str,
    *,
    chapter_uid: str | None = None,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
) -> tuple[int | None, int | None, dict[str, Any] | None]:
    chapter = resolve_chapter_segment_range(book_id, chapter_uid)
    if not chapter:
        return start_segment_no, end_segment_no, None
    return int(chapter["start_segment_no"]), int(chapter["end_segment_no"]), chapter
