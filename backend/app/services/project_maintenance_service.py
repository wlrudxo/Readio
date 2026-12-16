from __future__ import annotations

import shutil
from pathlib import Path
from collections.abc import Iterator
from typing import Any

from fastapi import HTTPException

from .document_v2_bootstrap_service import (
    bootstrap_document_v2,
    get_document_v2_status,
    recover_incomplete_document_v2_transactions,
    validate_existing_identity_dependencies,
)
from .generated_artifact_preservation_service import read_timeline_for_preservation
from .label_service import read_speaker_labels
from .project_service import BookPaths, ensure_project_dirs, get_book_paths, list_books, load_book
from .project_snapshot_service import (
    require_current_project_snapshot,
)
from .timeline_storage_service import write_timeline_file
from .project_state_service import acquire_project_operation
from .segment_identity_service import SEGMENT_AUDIO_FILENAME_RE
from .segment_override_service import read_segment_overrides
from ..utils.jsonl import emit_json_line
from ..utils.files import ArtifactReadError, read_json, write_json
from .segment_v2_service import read_segments


ORPHAN_PREVIEW_LIMIT = 20


def _relative_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _remove_path(path: Path, root: Path) -> str | None:
    if not path.exists():
        return None
    removed_path = _relative_path(path, root)
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    return removed_path


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _safe_unlink_generated_path(paths: BookPaths, stored_path: str) -> bool:
    raw_path = Path(stored_path)
    target = (raw_path if raw_path.is_absolute() else paths.project_dir / raw_path).resolve()
    allowed_roots = (paths.project_dir.resolve(), paths.workspace_dir.resolve())
    if not any(target == root or root in target.parents for root in allowed_roots):
        raise HTTPException(status_code=400, detail=f"Refusing to delete outside generated roots: {stored_path}")
    if target.is_file():
        target.unlink()
        return True
    return False


def _generated_targets(paths: BookPaths) -> list[Path]:
    source_dir = paths.source_dir
    return [
        paths.epub_contents_dir,
        source_dir / "chapters.json",
        source_dir / "extracted.txt",
        paths.document_model_json,
        paths.segments_jsonl,
        paths.segment_manifest_json,
        paths.speaker_labels_tsv,
        paths.project_dir / "audio",
        paths.timeline_json,
        paths.project_dir / "cache",
        paths.runtime_cache_dir,
        paths.audio_segments_dir,
    ]


def _valid_segment_uid_and_speaker(
    segments: list[dict[str, Any]],
    labels: list[dict[str, Any]],
) -> tuple[set[str], dict[str, str]]:
    segment_uid_by_no: dict[int, str] = {}
    for item in segments:
        segment_uid = str(item.get("segment_uid") or "").strip()
        if segment_uid and item.get("segment_no") is not None:
            segment_uid_by_no[int(item["segment_no"])] = segment_uid

    speaker_by_uid: dict[str, str] = {}
    for item in labels:
        if item.get("segment_no") is None:
            raise ArtifactReadError(
                "Orphan cleanup requires segment_no-based speaker labels"
            )
        segment_uid = segment_uid_by_no.get(int(item["segment_no"]))
        speaker = str(item.get("speaker") or "").strip()
        if segment_uid and speaker:
            speaker_by_uid[segment_uid] = speaker
    return set(segment_uid_by_no.values()), speaker_by_uid


def _scan_segment_audio_orphans(
    paths: BookPaths,
    *,
    valid_uids: set[str],
    published_speakers: dict[str, str],
) -> list[dict[str, Any]]:
    project_dir = paths.project_dir
    items: list[dict[str, Any]] = []
    for audio_file in sorted(paths.audio_segments_dir.glob("*.wav")):
        match = SEGMENT_AUDIO_FILENAME_RE.match(audio_file.name)
        if not match:
            reason = "invalid_segment_audio_filename"
            segment_uid = None
            speaker = None
        else:
            segment_uid, speaker = match.group(1), match.group(2)
            expected_speaker = published_speakers.get(segment_uid)
            if segment_uid not in valid_uids:
                reason = "segment_uid_not_in_current_segments"
            elif not expected_speaker:
                reason = "segment_has_no_published_audio"
            elif speaker != expected_speaker:
                reason = "speaker_mismatch"
            else:
                continue
        items.append(
            {
                "kind": "segment_audio",
                "reason": reason,
                "path": _relative_path(audio_file, project_dir),
                "size_bytes": _file_size(audio_file),
                "segment_uid": segment_uid,
                "speaker": speaker,
            }
        )
    return items


def _scan_timeline_orphans(
    timeline: dict[str, Any],
    *,
    valid_uids: set[str],
) -> list[dict[str, Any]]:
    timeline_items = timeline["items"]
    orphans: list[dict[str, Any]] = []
    for index, item in enumerate(timeline_items):
        if not isinstance(item, dict):
            orphans.append({"kind": "timeline_item", "reason": "invalid_timeline_item", "index": index})
            continue
        segment_uid = str(item.get("segment_uid") or "").strip()
        speaker = str(item.get("speaker_key_snapshot") or "").strip()
        if segment_uid in valid_uids:
            continue
        orphans.append(
            {
                "kind": "timeline_item",
                "reason": "segment_uid_not_in_current_segments",
                "index": index,
                "segment_uid": segment_uid or None,
                "speaker": speaker or None,
            }
        )
    return orphans


def _build_orphan_scan(
    book_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    snapshot = require_current_project_snapshot(book_id)
    resolved_book_id = str(snapshot["status"]["book_id"])
    paths = get_book_paths(resolved_book_id)
    labels = read_speaker_labels(resolved_book_id)
    timeline = read_timeline_for_preservation(resolved_book_id)

    audio_files = [path for path in paths.audio_segments_dir.glob("*.wav") if path.is_file()]
    timeline_items = timeline["items"]
    if not labels and (audio_files or timeline_items):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "orphan_cleanup_labels_required",
                "message": (
                    "Generated media exists but speaker labels are missing; "
                    "orphan cleanup was stopped without deleting files."
                ),
                "book_id": resolved_book_id,
                "audio_file_count": len(audio_files),
                "timeline_item_count": len(timeline_items),
            },
        )

    valid_uids, speaker_by_uid = _valid_segment_uid_and_speaker(
        snapshot["segments"],
        labels,
    )
    unlabeled_current_uids: set[str] = set()
    for audio_file in audio_files:
        match = SEGMENT_AUDIO_FILENAME_RE.match(audio_file.name)
        if not match:
            continue
        segment_uid = match.group(1)
        if segment_uid in valid_uids and segment_uid not in speaker_by_uid:
            unlabeled_current_uids.add(segment_uid)
    for item in timeline_items:
        segment_uid = str(item.get("segment_uid") or "").strip()
        if segment_uid in valid_uids and segment_uid not in speaker_by_uid:
            unlabeled_current_uids.add(segment_uid)
    if unlabeled_current_uids:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "orphan_cleanup_labels_incomplete",
                "message": (
                    "Current segment media has no matching speaker label; "
                    "orphan cleanup was stopped without deleting files."
                ),
                "book_id": resolved_book_id,
                "segment_uids": sorted(unlabeled_current_uids)[:ORPHAN_PREVIEW_LIMIT],
                "missing_label_count": len(unlabeled_current_uids),
            },
        )
    segment_audio = _scan_segment_audio_orphans(
        paths,
        valid_uids=valid_uids,
        published_speakers={
            item["segment_uid"]: item["speaker_key_snapshot"]
            for item in timeline_items
            if item.get("speaker_key_snapshot") and not item.get("skip_tts_snapshot")
        },
    )
    timeline_orphans = _scan_timeline_orphans(
        timeline,
        valid_uids=valid_uids,
    )
    items = [*segment_audio, *timeline_orphans]
    result = {
        "book_id": resolved_book_id,
        "title": snapshot["book"].get("title"),
        "orphan_count": len(items),
        "size_bytes": sum(int(item.get("size_bytes") or 0) for item in items),
        "counts": {
            "segment_audio": len(segment_audio),
            "timeline_items": len(timeline_orphans),
        },
        "items": items[:ORPHAN_PREVIEW_LIMIT],
    }
    return result, items, timeline


def scan_project_orphan_generated_media(book_id: str) -> dict[str, Any]:
    with acquire_project_operation(book_id, "scan_orphan_generated_media", blocking=True):
        result, _items, _timeline = _build_orphan_scan(book_id)
        return result


def scan_all_orphan_generated_media() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    books = list_books()
    for book in books:
        book_id = str(book["id"])
        try:
            result = scan_project_orphan_generated_media(book_id)
            if result["orphan_count"]:
                results.append(result)
        except HTTPException as exc:
            errors.append({"book_id": book_id, "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"book_id": book_id, "error": str(exc)})
    return {
        "status": "ok" if not errors else "partial",
        "book_count": len(books),
        "affected_book_count": len(results),
        "orphan_count": sum(int(item["orphan_count"]) for item in results),
        "size_bytes": sum(int(item["size_bytes"]) for item in results),
        "results": results,
        "errors": errors,
    }


def cleanup_project_orphan_generated_media(book_id: str) -> dict[str, Any]:
    with acquire_project_operation(book_id, "cleanup_orphan_generated_media", blocking=True):
        return _cleanup_project_orphan_generated_media_locked(book_id)


def _cleanup_project_orphan_generated_media_locked(book_id: str) -> dict[str, Any]:
    scan, full_items, timeline = _build_orphan_scan(book_id)
    paths = get_book_paths(scan["book_id"])
    deleted: list[str] = []

    if scan["counts"]["timeline_items"]:
        orphan_indexes = {
            int(item["index"])
            for item in full_items
            if item.get("kind") == "timeline_item" and item.get("index") is not None
        }
        kept = [
            item
            for index, item in enumerate(timeline["items"])
            if index not in orphan_indexes
        ]
        write_timeline_file(paths.timeline_json, {**timeline, "items": kept})

    for item in full_items:
        if item.get("kind") == "timeline_item":
            continue
        for relative_path in [item.get("path"), *(item.get("sidecars") or [])]:
            if isinstance(relative_path, str) and _safe_unlink_generated_path(paths, relative_path):
                deleted.append(relative_path)

    return {
        **scan,
        "deleted_count": len(deleted),
        "deleted": deleted[:ORPHAN_PREVIEW_LIMIT],
    }


def cleanup_all_orphan_generated_media() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    books = list_books()
    for book in books:
        book_id = str(book["id"])
        try:
            result = cleanup_project_orphan_generated_media(book_id)
            if result["orphan_count"] or result["deleted_count"]:
                results.append(result)
        except HTTPException as exc:
            errors.append({"book_id": book_id, "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"book_id": book_id, "error": str(exc)})
    return {
        "status": "ok" if not errors else "partial",
        "book_count": len(books),
        "affected_book_count": len(results),
        "orphan_count": sum(int(item["orphan_count"]) for item in results),
        "deleted_count": sum(int(item["deleted_count"]) for item in results),
        "size_bytes": sum(int(item["size_bytes"]) for item in results),
        "results": results,
        "errors": errors,
    }


def reset_generated_project_artifacts(book_id: str) -> dict[str, Any]:
    with acquire_project_operation(book_id, "reset_generated_project_artifacts", blocking=True):
        book = load_book(book_id)
        recover_incomplete_document_v2_transactions(book["id"])
        paths = get_book_paths(book["id"])
        previous_segments = read_segments(paths)
        segment_overrides = read_segment_overrides(book["id"])
        validate_existing_identity_dependencies(book["id"], paths, previous_segments)
        project_dir = paths.project_dir
        removed = [
            removed
            for target in _generated_targets(paths)
            if (removed := _remove_path(target, project_dir)) is not None
        ]
        ensure_project_dirs(book["id"])
        document_v2 = bootstrap_document_v2(
            book["id"],
            candidate_segment_overrides=segment_overrides,
            previous_segments_snapshot=previous_segments,
            operation_lock_acquired=True,
        )
        return {
            "book_id": book["id"],
            "title": book.get("title"),
            "removed": removed,
            "removed_count": len(removed),
            "document_v2": document_v2,
        }


def reset_all_generated_artifacts() -> dict[str, Any]:
    books = list_books()
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for book in books:
        try:
            results.append(reset_generated_project_artifacts(str(book["id"])))
        except HTTPException as exc:
            errors.append({"book_id": str(book.get("id")), "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"book_id": str(book.get("id")), "error": str(exc)})
    return {
        "status": "ok" if not errors else "partial",
        "book_count": len(books),
        "results": results,
        "errors": errors,
    }


def stream_rebuild_all_segments() -> Iterator[str]:
    books = list_books()
    total = max(1, len(books))
    rebuilt: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    yield emit_json_line({"type": "started", "total": total})
    for index, book in enumerate(books, start=1):
        book_id = str(book["id"])
        yield emit_json_line(
            {
                "type": "phase",
                "phase": "book",
                "message": f"{book_id} 세그먼트 재구성 중",
                "ui": {"code": "generation.rebuild", "params": [book_id]},
                "total": total,
            }
        )
        try:
            rebuilt.append({"book_id": book_id, **bootstrap_document_v2(book_id)})
        except HTTPException as exc:
            errors.append({"book_id": book_id, "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"book_id": book_id, "error": str(exc)})
        yield emit_json_line(
            {
                "type": "progress",
                "current": index,
                "completed": index,
                "total": total,
            }
        )
    yield emit_json_line(
        {
            "type": "complete",
            "result": {
                "status": "ok" if not errors else "partial",
                "book_count": len(rebuilt),
                "rebuilt": rebuilt,
                "errors": errors,
            },
        }
    )


def stream_update_outdated_document_v2_projects() -> Iterator[str]:
    books = list_books()
    total = max(1, len(books))
    updated: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    yield emit_json_line({"type": "started", "total": total})
    for index, book in enumerate(books, start=1):
        book_id = str(book["id"])
        yield emit_json_line(
            {
                "type": "phase",
                "phase": "book",
                "message": f"{book_id} 최신 상태 확인 중",
                "ui": {"code": "generation.check", "params": [book_id]},
                "total": total,
            }
        )
        try:
            status = get_document_v2_status(book_id)
            if not status["snapshot_current"]:
                yield emit_json_line(
                    {
                        "type": "phase",
                        "phase": "book",
                        "message": f"{book_id} document-v2 최신화 중",
                        "ui": {"code": "generation.update", "params": [book_id]},
                        "total": total,
                    }
                )
                updated.append({"book_id": book_id, **bootstrap_document_v2(book_id)})
            else:
                skipped.append({"book_id": book_id, "reason": "current"})
        except HTTPException as exc:
            errors.append({"book_id": book_id, "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"book_id": book_id, "error": str(exc)})
        yield emit_json_line(
            {
                "type": "progress",
                "current": index,
                "completed": index,
                "total": total,
            }
        )
    yield emit_json_line(
        {
            "type": "complete",
            "result": {
                "status": "ok" if not errors else "partial",
                "book_count": len(books),
                "updated_count": len(updated),
                "skipped_count": len(skipped),
                "updated": updated,
                "skipped": skipped,
                "errors": errors,
            },
        }
    )
