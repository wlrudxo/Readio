from __future__ import annotations

from typing import Any

from .label_service import read_speaker_labels
from .project_service import get_book_paths
from .segment_identity_service import SEGMENT_AUDIO_FILENAME_RE
from .timeline_storage_service import read_timeline_file
from ..utils.files import ArtifactReadError


def _build_segment_uid_by_no(items: list[dict[str, Any]]) -> dict[int, str]:
    index: dict[int, str] = {}
    for item in items:
        segment_uid = str(item.get("segment_uid") or "").strip()
        if not segment_uid or item.get("segment_no") is None:
            continue
        index[int(item["segment_no"])] = segment_uid
    return index


def _build_segment_no_by_uid(items: list[dict[str, Any]]) -> dict[str, int]:
    index: dict[str, int] = {}
    for item in items:
        segment_uid = str(item.get("segment_uid") or "").strip()
        if not segment_uid or item.get("segment_no") is None:
            continue
        index[segment_uid] = int(item["segment_no"])
    return index


def _segment_source_range(item: dict[str, Any]) -> tuple[str, int, int, int] | None:
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    path = str(source.get("path") or "").strip()
    block_index = source.get("block_index")
    text_start = source.get("text_start")
    text_end = source.get("text_end")
    if not path or block_index is None or text_start is None or text_end is None:
        return None
    try:
        start = int(text_start)
        end = int(text_end)
        if end <= start:
            return None
        return path, int(block_index), start, end
    except (TypeError, ValueError):
        return None


def _index_segments_by_block(
    segments: list[dict[str, Any]],
) -> dict[tuple[str, int], list[tuple[int, int, dict[str, Any]]]]:
    """Group source ranges by block so range lookups stay local instead of scanning the book."""
    index: dict[tuple[str, int], list[tuple[int, int, dict[str, Any]]]] = {}
    for item in sorted(segments, key=lambda item: int(item.get("segment_no") or 0)):
        item_range = _segment_source_range(item)
        if item_range is not None:
            index.setdefault(item_range[:2], []).append((item_range[2], item_range[3], item))
    return index


def _segments_contained_in_source_range(
    old_by_block: dict[tuple[str, int], list[tuple[int, int, dict[str, Any]]]],
    source_range: tuple[str, int, int, int],
) -> list[dict[str, Any]]:
    path, block_index, start, end = source_range
    return [
        item
        for item_start, item_end, item in old_by_block.get((path, block_index), [])
        if start <= item_start and item_end <= end
    ]


def _segments_covering_source_range(
    old_by_block: dict[tuple[str, int], list[tuple[int, int, dict[str, Any]]]],
    source_range: tuple[str, int, int, int],
) -> list[dict[str, Any]]:
    path, block_index, start, end = source_range
    return [
        item
        for item_start, item_end, item in old_by_block.get((path, block_index), [])
        if item_start <= start and end <= item_end
    ]


def _same_text_partition(whole: dict[str, Any], parts: list[dict[str, Any]]) -> bool:
    """Allow only a full split/merge. Whitespace between trimmed parts is not stored."""
    if len(parts) < 2:
        return False
    start = whole["source"]["text_start"]
    text = whole["text"]
    cursor = 0
    for part in parts:
        left = part["source"]["text_start"] - start
        right = part["source"]["text_end"] - start
        if left < cursor or text[cursor:left].strip() or text[left:right] != part["text"]:
            return False
        cursor = right
    return cursor == len(text)


def _inherit_speaker_from_old_segments(
    candidates: list[dict[str, Any]],
    labels_by_old_uid: dict[str, str],
) -> tuple[str | None, set[str]]:
    if not candidates:
        return None, set()

    speakers: set[str] = set()
    represented_uids: set[str] = set()
    for old_segment in candidates:
        old_uid = str(old_segment.get("segment_uid") or "").strip()
        speaker = labels_by_old_uid.get(old_uid)
        if not old_uid or not speaker:
            return None, set()
        speakers.add(speaker)
        represented_uids.add(old_uid)

    if len(speakers) != 1:
        return None, set()
    return next(iter(speakers)), represented_uids


def _build_remapped_speaker_labels_by_uid(
    labels: list[dict[str, Any]],
    old_segments: list[dict[str, Any]],
    new_segments: list[dict[str, Any]],
) -> dict[str, Any]:
    old_uid_by_no = _build_segment_uid_by_no(old_segments)
    new_no_by_uid = _build_segment_no_by_uid(new_segments)
    labels_by_uid: dict[str, str] = {}
    labels_by_old_uid: dict[str, str] = {}
    represented_old_uids: set[str] = set()

    if not old_segments and labels:
        valid_new_segment_nos = {
            int(item["segment_no"])
            for item in new_segments
            if item.get("segment_no") is not None
            and item["text_kind"] != "scene_break"
        }
        remapped: list[dict[str, Any]] = []
        for label in labels:
            segment_no = label.get("segment_no")
            speaker = str(label.get("speaker") or "").strip()
            if segment_no is None or not speaker:
                raise ArtifactReadError(
                    "Initial speaker labels must contain segment_no and a non-empty speaker"
                )
            normalized_segment_no = int(segment_no)
            if normalized_segment_no not in valid_new_segment_nos:
                raise ArtifactReadError(
                    "Initial speaker label does not resolve to a generated text segment: "
                    f"segment_no={normalized_segment_no}"
                )
            remapped.append({"segment_no": normalized_segment_no, "speaker": speaker})
        remapped.sort(key=lambda item: int(item["segment_no"]))
        return {
            "items": remapped,
            "result": {
                "preserved_count": len(remapped),
                "inherited_count": 0,
                "dropped_count": 0,
            },
        }

    for label in labels:
        segment_no = label.get("segment_no")
        speaker = str(label.get("speaker") or "").strip()
        if segment_no is None or not speaker:
            raise ArtifactReadError("Speaker labels require segment_no and a non-empty speaker")
        segment_uid = old_uid_by_no.get(int(segment_no))
        if not segment_uid:
            raise ArtifactReadError(f"Speaker label does not resolve to a previous segment: segment_no={segment_no}")
        labels_by_old_uid[segment_uid] = speaker
        if segment_uid not in new_no_by_uid:
            continue
        labels_by_uid[segment_uid] = speaker
        represented_old_uids.add(segment_uid)

    inherited_count = 0
    old_by_block = _index_segments_by_block(old_segments)
    new_by_block = _index_segments_by_block(new_segments)
    for new_segment in new_segments:
        new_uid = str(new_segment.get("segment_uid") or "").strip()
        if not new_uid or new_uid in labels_by_uid:
            continue
        source_range = _segment_source_range(new_segment)
        if source_range is None:
            continue
        candidates = _segments_contained_in_source_range(old_by_block, source_range)
        if not _same_text_partition(new_segment, candidates):
            candidates = _segments_covering_source_range(old_by_block, source_range)
            if len(candidates) != 1:
                continue
            old_segment = candidates[0]
            parts = _segments_contained_in_source_range(new_by_block, _segment_source_range(old_segment))
            if not _same_text_partition(old_segment, parts):
                continue
        inherited_speaker, inherited_old_uids = _inherit_speaker_from_old_segments(
            candidates, labels_by_old_uid,
        )
        if not inherited_speaker:
            continue
        labels_by_uid[new_uid] = inherited_speaker
        represented_old_uids.update(inherited_old_uids)
        inherited_count += 1

    remapped = [
        {"segment_no": new_no_by_uid[segment_uid], "speaker": labels_by_uid[segment_uid]}
        for segment_uid in sorted(labels_by_uid, key=lambda uid: new_no_by_uid[uid])
    ]
    return {
        "items": remapped,
        "result": {
            "preserved_count": len(remapped),
            "inherited_count": inherited_count,
            "dropped_count": len(set(labels_by_old_uid) - represented_old_uids),
        },
    }


def cleanup_audio_segments_for_removed_uids(book_id: str, removed_uids: set[str]) -> dict[str, Any]:
    paths = get_book_paths(book_id)
    deleted_count = 0
    if removed_uids:
        for audio_file in paths.audio_segments_dir.glob("*.wav"):
            match = SEGMENT_AUDIO_FILENAME_RE.fullmatch(audio_file.name)
            if match and match[1] in removed_uids and audio_file.is_file():
                audio_file.unlink(missing_ok=True)
                deleted_count += 1
    return {
        "deleted_audio_files": deleted_count,
    }


def _build_pruned_timeline_by_uid(
    timeline: dict[str, Any],
    *,
    new_segments: list[dict[str, Any]],
) -> dict[str, Any]:
    new_no_by_uid = _build_segment_no_by_uid(new_segments)
    items = timeline.get("items", []) if isinstance(timeline, dict) else []
    kept: list[dict[str, Any]] = []
    dropped_uids: set[str] = set()
    dropped_count = 0

    for item in items:
        if not isinstance(item, dict):
            continue
        segment_uid = str(item.get("segment_uid") or "").strip()
        if not segment_uid or segment_uid not in new_no_by_uid:
            if segment_uid:
                dropped_uids.add(segment_uid)
            dropped_count += 1
            continue
        kept.append(
            {
                **item,
                "segment_no": new_no_by_uid[segment_uid],
            }
        )

    kept.sort(key=lambda item: int(item["segment_no"]))
    next_payload: dict[str, Any] = {"items": kept}
    if "unresolved_items" in timeline:
        next_payload["unresolved_items"] = list(timeline.get("unresolved_items", []))
    return {
        "payload": next_payload,
        "dropped_uids": sorted(dropped_uids),
        "result": {
            "preserved_count": len(kept),
            "dropped_count": dropped_count,
        },
    }


def read_timeline_for_preservation(book_id: str) -> dict[str, Any]:
    path = get_book_paths(book_id).timeline_json
    return read_timeline_file(path)


def build_generated_artifact_preservation_plan(
    book_id: str,
    *,
    old_segments: list[dict[str, Any]],
    new_segments: list[dict[str, Any]],
) -> dict[str, Any]:
    old_uids = set(_build_segment_no_by_uid(old_segments))
    new_uids = set(_build_segment_no_by_uid(new_segments))
    label_plan = _build_remapped_speaker_labels_by_uid(
        read_speaker_labels(book_id),
        old_segments,
        new_segments,
    )
    timeline_plan = _build_pruned_timeline_by_uid(
        read_timeline_for_preservation(book_id),
        new_segments=new_segments,
    )
    stale_audio_uids = (old_uids - new_uids) | set(timeline_plan["dropped_uids"])
    return {
        "speaker_labels": label_plan["items"],
        "timeline": timeline_plan["payload"],
        "stale_audio_uids": sorted(stale_audio_uids),
        "result": {
            "speaker_labels": label_plan["result"],
            "timeline": timeline_plan["result"],
        },
    }
