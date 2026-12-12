from __future__ import annotations

from bisect import bisect_left

from fastapi import HTTPException


def build_segment_uid_index(segment_items: list[dict] | object) -> dict[str, dict[str, object]]:
    if not isinstance(segment_items, list):
        return {}

    segment_uid_index: dict[str, dict[str, object]] = {}
    for item in segment_items:
        if not isinstance(item, dict):
            continue
        segment_uid = str(item.get("segment_uid") or "").strip()
        path = str(item.get("path") or "").strip()
        segment_no = item.get("segment_no")
        block_index = item.get("block_index")
        if not segment_uid or not path or segment_no is None or block_index is None:
            continue
        try:
            normalized_segment_no = int(segment_no)
            normalized_block_index = int(block_index)
        except (TypeError, ValueError):
            continue
        segment_uid_index[segment_uid] = {
            "segmentNo": normalized_segment_no,
            "path": path,
            "blockIndex": normalized_block_index,
        }
    return segment_uid_index


def build_segment_no_index(segment_items: list[dict] | object) -> dict[str, dict[str, object]]:
    if not isinstance(segment_items, list):
        return {}

    segment_no_index: dict[str, dict[str, object]] = {}
    for item in segment_items:
        if not isinstance(item, dict):
            continue
        segment_uid = str(item.get("segment_uid") or "").strip()
        path = str(item.get("path") or "").strip()
        segment_no = item.get("segment_no")
        block_index = item.get("block_index")
        if not path or segment_no is None or block_index is None:
            continue
        try:
            normalized_segment_no = int(segment_no)
            normalized_block_index = int(block_index)
        except (TypeError, ValueError):
            continue
        segment_no_index[str(normalized_segment_no)] = {
            "segmentNo": normalized_segment_no,
            "segmentUid": segment_uid or None,
            "path": path,
            "blockIndex": normalized_block_index,
        }
    return segment_no_index


def build_navigation_target(
    *,
    path: str | None,
    segment_no: int | None,
    segment_no_index: dict[str, dict[str, object]],
) -> dict[str, object] | None:
    normalized_path = str(path or "").strip()
    if not normalized_path:
        return None
    if segment_no is None:
        return {
            "kind": "path",
            "path": normalized_path,
            "segment_no": None,
            "segment_uid": None,
        }

    normalized_segment_no = int(segment_no)
    index_entry = segment_no_index.get(str(normalized_segment_no))
    if not index_entry:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Reader navigation target references a segment that is missing from segment_no_index.",
                "code": "reader_segment_index_missing",
                "segment_no": normalized_segment_no,
                "path": normalized_path,
            },
        )
    return {
        "kind": "segment",
        "path": str(index_entry.get("path") or ""),
        "segment_no": normalized_segment_no,
        "segment_uid": index_entry.get("segmentUid"),
        "block_index": index_entry.get("blockIndex"),
    }


def build_reader_navigation_maps(
    *,
    spine_paths: list[str],
    segment_items: list[dict],
) -> dict[str, object]:
    first_segment_by_path: dict[str, int] = {}
    last_segment_by_path: dict[str, int] = {}
    first_text_segment_by_path: dict[str, int] = {}
    last_text_segment_by_path: dict[str, int] = {}
    first_segment_by_path_block_index: dict[str, dict[int, dict[str, object]]] = {}

    for item in segment_items:
        path = str(item.get("path") or "").strip()
        block_index = item.get("block_index")
        segment_no = item.get("segment_no")
        if not path or block_index is None or segment_no is None:
            continue
        try:
            normalized_block_index = int(block_index)
            normalized_segment_no = int(segment_no)
        except (TypeError, ValueError):
            continue

        previous_first_segment = first_segment_by_path.get(path)
        first_segment_by_path[path] = (
            normalized_segment_no
            if previous_first_segment is None
            else min(previous_first_segment, normalized_segment_no)
        )
        previous_last_segment = last_segment_by_path.get(path)
        last_segment_by_path[path] = (
            normalized_segment_no
            if previous_last_segment is None
            else max(previous_last_segment, normalized_segment_no)
        )

        if str(item.get("content_kind") or "").strip() == "text":
            previous_first_text_segment = first_text_segment_by_path.get(path)
            first_text_segment_by_path[path] = (
                normalized_segment_no
                if previous_first_text_segment is None
                else min(previous_first_text_segment, normalized_segment_no)
            )
            previous_last_text_segment = last_text_segment_by_path.get(path)
            last_text_segment_by_path[path] = (
                normalized_segment_no
                if previous_last_text_segment is None
                else max(previous_last_text_segment, normalized_segment_no)
            )

        path_segment_map = first_segment_by_path_block_index.setdefault(path, {})
        previous_segment = path_segment_map.get(normalized_block_index)
        if previous_segment is None or normalized_segment_no < int(previous_segment.get("segment_no", normalized_segment_no)):
            path_segment_map[normalized_block_index] = {
                "segment_no": normalized_segment_no,
                "segment_uid": item.get("segment_uid"),
            }

    spine_boundaries: dict[str, dict[str, object]] = {}
    for rel_path in spine_paths:
        first_segment_no = first_segment_by_path.get(rel_path)
        last_segment_no = last_segment_by_path.get(rel_path)
        first_text_segment_no = first_text_segment_by_path.get(rel_path)
        last_text_segment_no = last_text_segment_by_path.get(rel_path)
        spine_boundaries[rel_path] = {
            "firstSegmentNo": int(first_segment_no) if first_segment_no is not None else None,
            "lastSegmentNo": int(last_segment_no) if last_segment_no is not None else None,
            "firstAnchorSegmentNo": int(first_segment_no) if first_segment_no is not None else None,
            "lastAnchorSegmentNo": int(last_segment_no) if last_segment_no is not None else None,
            "firstTextSegmentNo": int(first_text_segment_no) if first_text_segment_no is not None else None,
            "lastTextSegmentNo": int(last_text_segment_no) if last_text_segment_no is not None else None,
            "hasSegments": first_segment_no is not None,
            "hasAnchors": first_segment_no is not None,
            "hasTextSegments": first_text_segment_no is not None,
            "hasTextAnchors": first_text_segment_no is not None,
        }

    return {
        "first_segment_by_path": first_segment_by_path,
        "last_segment_by_path": last_segment_by_path,
        "first_text_segment_by_path": first_text_segment_by_path,
        "last_text_segment_by_path": last_text_segment_by_path,
        "first_segment_by_path_block_index": first_segment_by_path_block_index,
        "spine_boundaries": spine_boundaries,
    }


def build_document_segment_range(
    *,
    spine_paths: list[str],
    first_segment_by_path: dict[str, int],
    last_segment_by_path: dict[str, int],
    first_text_segment_by_path: dict[str, int],
    last_text_segment_by_path: dict[str, int],
) -> dict[str, int | None]:
    start_segment_no = next(
        (int(first_segment_by_path[path]) for path in spine_paths if path in first_segment_by_path),
        None,
    )
    end_segment_no = next(
        (int(last_segment_by_path[path]) for path in reversed(spine_paths) if path in last_segment_by_path),
        None,
    )
    start_text_segment_no = next(
        (int(first_text_segment_by_path[path]) for path in spine_paths if path in first_text_segment_by_path),
        None,
    )
    end_text_segment_no = next(
        (int(last_text_segment_by_path[path]) for path in reversed(spine_paths) if path in last_text_segment_by_path),
        None,
    )
    return {
        "start_segment_no": start_segment_no,
        "end_segment_no": end_segment_no,
        "start_text_segment_no": start_text_segment_no,
        "end_text_segment_no": end_text_segment_no,
    }


def enrich_chapters_with_target_segments(
    *,
    chapters: list[dict],
    spine_paths: list[str],
    segment_no_index: dict[str, dict[str, object]],
) -> list[dict]:
    spine_order = {path: index for index, path in enumerate(spine_paths)}
    ordered_segments = sorted(
        ((spine_order[entry["path"]], int(entry["blockIndex"]), int(no))
         for no, entry in segment_no_index.items()),
    )
    segment_positions = [(spine, block) for spine, block, _ in ordered_segments]

    def chapter_position(chapter: dict) -> tuple[int, int]:
        path = chapter["path"]
        return spine_order[path], int(chapter["block_index"])

    chapter_starts = sorted((chapter_position(c), index, c) for index, c in enumerate(chapters))
    enriched = []
    for index, (start, _, chapter) in enumerate(chapter_starts):
        end = chapter_starts[index + 1][0] if index + 1 < len(chapter_starts) else (len(spine_paths), 0)
        lower = bisect_left(segment_positions, start)
        upper = bisect_left(segment_positions, end)
        first = ordered_segments[lower][2] if lower < upper else None
        last = ordered_segments[upper - 1][2] if lower < upper else None
        target = first if first is not None and segment_no_index[str(first)]["path"] == chapter["path"] else None
        enriched.append({
            **{key: value for key, value in chapter.items() if key != "anchor"},
            "navigation": build_navigation_target(path=chapter["path"], segment_no=target, segment_no_index=segment_no_index),
            "range": {"start_segment_no": first, "end_segment_no": last,
                      "start_text_segment_no": first, "end_text_segment_no": last},
            "label_range": {"start_segment_no": first, "end_segment_no": last},
        })
    return enriched
