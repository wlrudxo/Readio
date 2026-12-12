from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from .project_service import get_book_paths, load_book
from ..utils.files import ArtifactReadError, read_json


SEGMENT_OVERRIDES_SCHEMA_VERSION = 1


def read_segment_overrides(book_id: str) -> dict[str, Any]:
    load_book(book_id)
    paths = get_book_paths(book_id)
    exists = paths.segment_overrides_json.exists()
    payload = read_json(paths.segment_overrides_json, default=None)
    if not exists:
        return {"schema_version": SEGMENT_OVERRIDES_SCHEMA_VERSION, "splits": []}
    if not isinstance(payload, dict):
        raise ArtifactReadError(
            f"Segment override artifact must be a JSON object: {paths.segment_overrides_json}"
        )
    if payload.get("schema_version") != SEGMENT_OVERRIDES_SCHEMA_VERSION:
        raise ArtifactReadError(
            f"Unsupported segment override schema at {paths.segment_overrides_json}: "
            f"{payload.get('schema_version')!r}"
        )
    splits = payload.get("splits")
    if not isinstance(splits, list):
        raise ArtifactReadError(
            f"Segment override splits must be a list: {paths.segment_overrides_json}"
        )
    if any(not isinstance(item, dict) for item in splits):
        raise ArtifactReadError(
            f"Segment override split entries must be objects: {paths.segment_overrides_json}"
        )
    return {
        "schema_version": SEGMENT_OVERRIDES_SCHEMA_VERSION,
        "splits": list(splits),
    }


def _split_id(source: dict[str, Any], parts: list[str]) -> str:
    digest = hashlib.sha1(
        json.dumps(
            {"source": source, "parts": parts},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return f"split_{digest[:12]}"


def _parts_error(parts: list[str]) -> str | None:
    if len(parts) < 2:
        return "segment split requires at least two parts"
    if any(not part for part in parts):
        return "segment split parts must not be empty"
    return None


def _char_label(text: str, index: int) -> str:
    if index >= len(text):
        return "(end of text)"
    char = text[index]
    # Spaces are invisible in JSON output; name them.
    return f"{char!r} {unicodedata.name(char, 'U+%04X' % ord(char))}" if char.isspace() else repr(char)


def _first_difference(original: str, joined: str) -> dict[str, Any]:
    index = next((i for i, (a, b) in enumerate(zip(original, joined)) if a != b), min(len(original), len(joined)))
    return {"index": index, "context": original[max(0, index - 10):index] + "⟨here⟩" + original[index:index + 10],
            "original": _char_label(original, index), "joined": _char_label(joined, index)}


def _segment_source_key(segment: dict[str, Any]) -> dict[str, Any]:
    source = segment.get("source") if isinstance(segment.get("source"), dict) else {}
    required = {
        "path": str(source.get("path") or "").strip(),
        "block_index": source.get("block_index"),
        "text_start": source.get("text_start"),
        "text_end": source.get("text_end"),
    }
    if not required["path"] or required["block_index"] is None:
        raise HTTPException(status_code=400, detail="segment source is incomplete")
    return {
        "path": required["path"],
        "block_index": int(required["block_index"]),
        "text_start": int(required["text_start"]),
        "text_end": int(required["text_end"]),
    }


def _ranges_overlap(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if str(left.get("path")) != str(right.get("path")):
        return False
    if int(left.get("block_index")) != int(right.get("block_index")):
        return False
    left_start = int(left.get("text_start"))
    left_end = int(left.get("text_end"))
    right_start = int(right.get("text_start"))
    right_end = int(right.get("text_end"))
    return left_start < right_end and right_start < left_end


def _split_requests(splits: Any) -> list[tuple[int, list[str]]]:
    """Check the shape of the hand-written split list: [{"segment_no": N, "parts": [...]}, ...]."""
    if not isinstance(splits, list) or not splits:
        raise HTTPException(status_code=400, detail="segment splits must be a non-empty JSON array")
    requests: list[tuple[int, list[str]]] = []
    for item in splits:
        if (
            not isinstance(item, dict)
            or set(item) != {"segment_no", "parts"}
            or isinstance(item["segment_no"], bool)
            or not isinstance(item["segment_no"], int)
            or not isinstance(item["parts"], list)
            or not all(isinstance(part, str) for part in item["parts"])
        ):
            raise HTTPException(
                status_code=400,
                detail={"message": 'each split must be {"segment_no": <int>, "parts": [<str>, ...]}', "split": item},
            )
        requests.append((item["segment_no"], item["parts"]))
    segment_nos = [segment_no for segment_no, _parts in requests]
    repeated = sorted({segment_no for segment_no in segment_nos if segment_nos.count(segment_no) > 1})
    if repeated:
        raise HTTPException(
            status_code=400,
            detail={"message": "segment_no repeats in the split list", "segment_nos": repeated},
        )
    return sorted(requests)


def _renumbering(old_segments: list[dict[str, Any]], new_segments: list[dict[str, Any]]) -> list[dict[str, int]]:
    """Runs of old segment_no that moved by the same shift; split originals fall in the gaps between runs."""
    new_no_by_uid = {item["segment_uid"]: int(item["segment_no"]) for item in new_segments}
    runs: list[dict[str, int]] = []
    for item in old_segments:
        new_no = new_no_by_uid.get(item["segment_uid"])
        if new_no is None:
            continue
        old_no = int(item["segment_no"])
        if runs and runs[-1]["shift"] == new_no - old_no:
            runs[-1]["old_end"] = old_no
        else:
            runs.append({"old_start": old_no, "old_end": old_no, "shift": new_no - old_no})
    return runs


def add_segment_split_overrides(
    book_id: str,
    splits: Any,
    *,
    created_by: str = "manual",
    reason: str = "manual_split",
    note: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Apply several splits, addressed by the segment numbers before this call, in one rebuild.

    Returns only after the new snapshot is committed, so an immediate read sees the new numbering.
    """
    from .project_state_service import acquire_project_operation

    requests = _split_requests(splits)
    with acquire_project_operation(book_id, "segment_split", blocking=False):
        return _add_segment_split_overrides_locked(
            book_id,
            requests,
            created_by=created_by,
            reason=reason,
            note=note,
            on_event=on_event,
        )


def _add_segment_split_overrides_locked(
    book_id: str,
    requests: list[tuple[int, list[str]]],
    *,
    created_by: str,
    reason: str,
    note: str | None,
    on_event: Callable[[dict[str, Any]], None] | None,
) -> dict[str, Any]:
    from .document_v2_bootstrap_service import (
        bootstrap_document_v2,
        recover_incomplete_document_v2_transactions,
    )
    from .project_snapshot_service import require_current_project_snapshot
    from .segment_repository import require_v2_segments

    recover_incomplete_document_v2_transactions(book_id)
    load_book(book_id)
    snapshot = require_current_project_snapshot(book_id)
    old_segments = snapshot["segments"]
    segments_by_no = {int(item["segment_no"]): item for item in old_segments}

    # Check every split before failing so one call reports all problems; nothing is written on error.
    errors: list[dict[str, Any]] = []
    planned: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for segment_no, parts in requests:
        segment = segments_by_no.get(segment_no)
        if segment is None:
            errors.append({"segment_no": segment_no, "error": "segment_no not found"})
            continue
        if error := _parts_error(parts):
            errors.append({"segment_no": segment_no, "error": error})
            continue
        if "".join(parts) != segment["text"]:
            errors.append({
                "segment_no": segment_no,
                "error": "segment split parts must concatenate exactly to the original segment text",
                "original_text": segment["text"],
                "joined_parts": "".join(parts),
                "first_difference": _first_difference(segment["text"], "".join(parts)),
            })
            continue
        source = _segment_source_key(segment)
        override = {
            "id": _split_id(source, parts),
            "source": source,
            "parts": parts,
            "created_by": str(created_by or "manual"),
            "reason": str(reason or "manual_split"),
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        if note:
            override["note"] = str(note)
        planned.append((segment_no, segment, override))

    remaining_splits = []
    for split in snapshot["segment_overrides"]["splits"]:
        overlapping = [(no, override["source"]) for no, _segment, override in planned
                       if _ranges_overlap(override["source"], split["source"])]
        errors.extend(
            {"segment_no": no, "error": "segment split override overlaps an existing split", "existing": split["source"]}
            for no, source in overlapping
            if source != split["source"]
        )
        if not overlapping:
            remaining_splits.append(split)
    if errors:
        raise HTTPException(
            status_code=400,
            detail={
                "message": f"{len(errors)} of {len(requests)} splits are invalid; nothing was applied",
                "errors": sorted(errors, key=lambda item: item["segment_no"]),
            },
        )
    remaining_splits.extend(override for _no, _segment, override in planned)
    remaining_splits.sort(
        key=lambda item: (item["source"]["path"], int(item["source"]["block_index"]), int(item["source"]["text_start"]))
    )
    if on_event is not None:
        on_event({"type": "phase", "phase": "validated", "message": f"{len(planned)} split(s) validated"})

    bootstrap_result = bootstrap_document_v2(
        book_id,
        candidate_segment_overrides={"schema_version": SEGMENT_OVERRIDES_SCHEMA_VERSION, "splits": remaining_splits},
        previous_segments_snapshot=old_segments,
        # A split changes only segment inputs of a current snapshot, so its document model is reused
        # instead of re-extracting the EPUB.
        current_document_model=snapshot["document_model"],
        operation_lock_acquired=True,
        on_event=on_event,
    )
    # Read back the committed snapshot: what the caller prints is what the next reader sees.
    new_segments = require_v2_segments(book_id)
    results = []
    for segment_no, segment, override in planned:
        parts = _segments_for_source(new_segments, override["source"])
        results.append({
            "original_segment_no": segment_no,
            "original_segment_uid": segment["segment_uid"],
            "override": override,
            "new_segments": [
                {"segment_no": int(item["segment_no"]), "segment_uid": item["segment_uid"], "text": item["text"]}
                for item in parts
            ],
            "relabel_range": {"start": int(parts[0]["segment_no"]), "end": int(parts[-1]["segment_no"])},
        })
    return {
        "status": "ok",
        "book_id": book_id,
        "project_revision": bootstrap_result["project_revision"],
        "splits": results,
        "renumbering": _renumbering(old_segments, new_segments),
        "document_v2": bootstrap_result,
    }


def _segments_for_source(segments: list[dict[str, Any]], source: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in segments
        if item["source"]["path"] == source["path"]
        and int(item["source"]["block_index"]) == source["block_index"]
        and int(item["source"]["text_start"]) >= source["text_start"]
        and int(item["source"]["text_end"]) <= source["text_end"]
    ]


def apply_segment_overrides(
    book_id: str,
    *,
    path: str,
    block_index: int,
    block_text: str,
    segments: list[dict[str, Any]],
    overrides: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if overrides is None:
        overrides = read_segment_overrides(book_id).get("splits", [])
    block_overrides: list[dict[str, Any]] = []
    for override in overrides:
        source = override.get("source") if isinstance(override.get("source"), dict) else {}
        if str(source.get("path") or "") != path:
            continue
        if int(source.get("block_index") or -1) != int(block_index):
            continue
        parts = override.get("parts")
        if not isinstance(parts, list) or len(parts) < 2:
            continue
        block_overrides.append(override)

    if not block_overrides:
        return segments

    block_overrides.sort(key=lambda item: int(item["source"]["text_start"]))
    applied = segments
    for override in block_overrides:
        source = override["source"]
        source_text = block_text[int(source["text_start"]) : int(source["text_end"])]
        override_text = "".join(str(part) for part in override["parts"])
        if source_text != override_text:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "segment split override no longer matches the source text",
                    "override_id": override.get("id"),
                    "source": source,
                },
            )
        applied = _apply_one_split_override(applied, override)
    return applied


def _trimmed_segment(text: str, start: int) -> dict[str, Any] | None:
    left_trim = len(text) - len(text.lstrip())
    right_trim = len(text) - len(text.rstrip())
    trimmed = text.strip()
    if not trimmed:
        return None
    return {
        "text": trimmed,
        "text_start": start + left_trim,
        "text_end": start + len(text) - right_trim,
    }


def _apply_one_split_override(segments: list[dict[str, Any]], override: dict[str, Any]) -> list[dict[str, Any]]:
    source = override["source"]
    start = int(source["text_start"])
    end = int(source["text_end"])
    parts = [str(part) for part in override["parts"]]
    if start >= end or not parts:
        return segments

    result: list[dict[str, Any]] = []
    inserted = False
    for segment in segments:
        segment_start = int(segment["text_start"])
        segment_end = int(segment["text_end"])
        if segment_end <= start or segment_start >= end:
            result.append(segment)
            continue

        if segment_start < start:
            head = _trimmed_segment(str(segment["text"])[: start - segment_start], segment_start)
            if head is not None:
                result.append(head)

        if not inserted:
            offset = start
            for part in parts:
                # Whitespace at a part's edge (the space between two speakers) is trimmed like any
                # segment text, and the source offsets must move with it or ruby ranges shift.
                trimmed = _trimmed_segment(part, offset)
                if trimmed is not None:
                    result.append(trimmed)
                offset += len(part)
            inserted = True

        if segment_end > end:
            tail = _trimmed_segment(str(segment["text"])[end - segment_start :], end)
            if tail is not None:
                result.append(tail)

    return result if inserted else segments
