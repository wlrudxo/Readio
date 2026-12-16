from __future__ import annotations

from typing import Any

from ..ui_error import UiError
from .segment_identity_service import segment_number
from .segment_status_service import (
    build_segment_state_items,
    compact_segment_status_items,
    compose_labeled_tts_segments,
    parse_segment_filter,
    read_speaker_label_map,
)
from .timeline_service import get_generated_segment_keys
from .project_snapshot_service import require_current_project_snapshot
from .ruby_annotation_service import RUBY_SCHEMA_VERSION, project_segment_ruby


def flatten_v2_segment(item: dict[str, Any]) -> dict[str, Any]:
    segment_no = segment_number(item)
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    tts = item.get("tts") if isinstance(item.get("tts"), dict) else {}
    flattened = {
        **item,
        "segment_no": segment_no,
        "path": item.get("path", source.get("path")),
        "block_index": item.get("block_index", source.get("block_index")),
        "sentence_index": item.get("sentence_index", source.get("sentence_index")),
        "text_start": item.get("text_start", source.get("text_start")),
        "text_end": item.get("text_end", source.get("text_end")),
    }
    if "skip" in tts:
        flattened["skip_tts"] = bool(tts.get("skip"))
    if tts.get("pause_ms") is not None:
        flattened["pause_ms"] = tts.get("pause_ms")
    if tts.get("text_override") is not None:
        flattened["tts_text"] = tts.get("text_override")
    return flattened


def flatten_v2_segment_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [flatten_v2_segment(item) for item in items]


def get_segments(book_id: str) -> list[dict]:
    snapshot = require_current_project_snapshot(book_id)
    # Gaiji text applies even with ruby off, so every book needs current annotations.
    if snapshot["document_model"].get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
        raise UiError(409, "루비 주석이 준비되지 않았습니다. 제작 탭에서 루비 설정을 미리보기 후 저장하세요.", "library.ruby")
    return flatten_v2_segment_items(project_segment_ruby(snapshot["segments"], snapshot["document_model"]))
def _compose_tts_segments(book_id: str) -> list[dict]:
    segments = get_segments(book_id)
    return compose_labeled_tts_segments(segments, read_speaker_label_map(book_id))


def select_tts_segments(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: str | None = None,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
) -> list[dict[str, Any]]:
    items = _compose_tts_segments(book_id)
    items = [item for item in items if item.get("content_kind") == "text"]
    speaker_filter = parse_segment_filter(speakers)
    kind_filter = parse_segment_filter(kinds)
    path_filter = (path or "").strip() or None

    if start_segment_no is not None:
        items = [item for item in items if int(item["segment_no"]) >= int(start_segment_no)]

    if end_segment_no is not None:
        items = [item for item in items if int(item["segment_no"]) <= int(end_segment_no)]

    if path_filter:
        items = [item for item in items if item.get("path") == path_filter]

    if speaker_filter:
        items = [item for item in items if item.get("speaker") in speaker_filter]

    if kind_filter:
        items = [item for item in items if item.get("text_kind") in kind_filter]

    if only_unprocessed:
        processed_keys = get_generated_segment_keys(book_id)
        items = [
            item
            for item in items
            if f"uid:{item.get('segment_uid')}" not in processed_keys
        ]

    if offset:
        items = items[offset:]

    if limit is not None:
        items = items[:limit]

    return items


def get_segments_with_status(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: str | None = None,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
) -> list[dict[str, Any]]:
    return build_segment_state_items(
        book_id,
        get_segments(book_id),
        start_segment_no=start_segment_no,
        end_segment_no=end_segment_no,
        limit=limit,
        offset=offset,
        path=path,
        speakers=speakers,
        kinds=kinds,
        only_unprocessed=only_unprocessed,
    )


def get_segments_view(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: str | None = None,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
    generation_settings: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return build_segment_state_items(
        book_id,
        get_segments(book_id),
        start_segment_no=start_segment_no,
        end_segment_no=end_segment_no,
        limit=limit,
        offset=offset,
        path=path,
        speakers=speakers,
        kinds=kinds,
        only_unprocessed=only_unprocessed,
        generation_settings=generation_settings,
    )


def get_segment_view(
    book_id: str,
    segment_no: int,
    *,
    generation_settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    items = get_segments_view(
        book_id,
        start_segment_no=int(segment_no),
        end_segment_no=int(segment_no),
        limit=1,
        generation_settings=generation_settings,
    )
    return items[0] if items else None


def get_segments_status_index(
    book_id: str,
    *,
    generation_settings: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    items = build_segment_state_items(book_id, get_segments(book_id), generation_settings=generation_settings)
    return compact_segment_status_items(items)


def get_segments_status_index_with_detail(
    book_id: str,
    segment_no: int,
    *,
    generation_settings: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Build the status index and selected detail from one validated snapshot."""
    items = build_segment_state_items(book_id, get_segments(book_id), generation_settings=generation_settings)
    normalized_segment_no = int(segment_no)
    selected_item = next(
        (item for item in items if int(item["segment_no"]) == normalized_segment_no),
        None,
    )
    return compact_segment_status_items(items), selected_item


def summarize_generated_audio(items: list[dict[str, Any]]) -> dict[str, int]:
    generated_audio_count = 0
    duration_missing_count = 0
    total_duration_ms = 0

    for item in items:
        if not bool(item.get("has_segment_audio", False)):
            continue

        generated_audio_count += 1
        try:
            duration_ms = max(0, int(item.get("duration_ms") or 0))
        except (TypeError, ValueError):
            duration_ms = 0

        if duration_ms <= 0:
            duration_missing_count += 1
            continue
        total_duration_ms += duration_ms

    return {
        "generated_audio_count": generated_audio_count,
        "duration_missing_count": duration_missing_count,
        "total_duration_ms": total_duration_ms,
    }
