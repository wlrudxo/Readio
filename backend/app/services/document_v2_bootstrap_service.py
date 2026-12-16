from __future__ import annotations

import logging
import shutil
import stat
import time
import uuid
import zipfile
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError, error_message
from .timeline_storage_service import encode_timeline
from .document_model_service import build_document_model
from .extract_service import ensure_epub_contents, find_epub_cover_member
from .generated_artifact_preservation_service import (
    build_generated_artifact_preservation_plan,
    cleanup_audio_segments_for_removed_uids,
    read_timeline_for_preservation,
)
from .label_service import read_speaker_labels, serialize_speaker_labels
from .project_service import (
    BookPaths,
    build_book_record_candidate,
    build_library_stats_from_document_model,
    build_voice_generation_stats,
    get_book_paths,
    load_book,
    stored_book_record,
)
from .project_state_service import (
    acquire_project_operation,
    build_next_project_state,
    read_project_revision,
    require_project_revision,
)
from .project_snapshot_service import (
    document_v2_transaction_dirs,
    document_v2_transaction_root,
    inspect_project_snapshot,
)
from .reader_cache_service import (
    is_reader_cache_fresh,
    read_reader_cache,
    reader_document_source_mtimes,
    write_reader_cache,
)
from .reader_document_service import (
    build_reader_document_candidate,
    build_viewer_payload_candidate,
    load_reader_source_html,
    VIEWER_DOCUMENT_CACHE_NAME,
    VIEWER_DOCUMENT_CACHE_VERSION,
)
from .segmentation_ruleset_service import (
    build_segment_manifest,
    describe_segment_manifest_status,
    load_segmentation_settings,
    read_segment_manifest,
)
from .segment_v2_service import build_v2_segments, read_segments, stored_segments
from .segment_override_service import read_segment_overrides
from .segment_service import flatten_v2_segment_items
from ..utils.jsonl import emit_json_line
from ..utils.files import restore_backup_file, ArtifactReadError, ensure_dir, read_json, replace_with_retry, write_json, write_text_atomic
from ..utils.jsonl import read_jsonl, write_jsonl


SEGMENT_PREVIEW_LIMIT = 5
TRANSACTION_JOURNAL_NAME = "transaction.json"
TRANSACTION_SCHEMA_VERSION = 2
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _PreparedDocumentV2Rebuild:
    book_id: str
    paths: BookPaths
    expected_revision: int
    next_project_state: dict[str, Any]
    model: dict[str, Any]
    # False when the stored document model was reused (split-only rebuild): it is neither restaged nor rewritten.
    model_changed: bool
    segments: list[dict[str, Any]]
    segment_manifest: dict[str, Any]
    segment_overrides: dict[str, Any]
    preservation: dict[str, Any]
    book: dict[str, Any]
    reader_document: dict[str, Any]


@dataclass(frozen=True)
class _StagedArtifact:
    name: str
    target: Path
    staged: Path
    backup: Path
    existed: bool


def _transaction_root(paths: BookPaths) -> Path:
    return document_v2_transaction_root(paths)


def _transaction_dirs(paths: BookPaths) -> list[Path]:
    return document_v2_transaction_dirs(paths)


def _read_transaction_journal(transaction_dir: Path) -> dict[str, Any] | None:
    """The journal is written last during staging; a directory without one is an unfinished stage."""
    journal = read_json(transaction_dir / TRANSACTION_JOURNAL_NAME, default=None)
    if journal is not None and journal["schema_version"] != TRANSACTION_SCHEMA_VERSION:
        raise ArtifactReadError(f"Unsupported document-v2 transaction journal in {transaction_dir}: {journal['schema_version']!r}")
    return journal


def _remove_transaction_dir(paths: BookPaths, transaction_dir: Path) -> None:
    shutil.rmtree(transaction_dir, ignore_errors=True)
    try:
        _transaction_root(paths).rmdir()
    except OSError:
        pass


def _restore_transaction_targets(paths: BookPaths, transaction_dir: Path, journal: dict[str, Any]) -> None:
    # Restore project_state last so an interrupted restore still reads as the newer revision.
    state_path = paths.project_state_json.relative_to(paths.project_dir).as_posix()
    targets = journal["targets"]
    ordered = [item for item in reversed(targets) if item["relative_path"] != state_path] +         [item for item in targets if item["relative_path"] == state_path]
    for item in ordered:
        target = paths.project_dir / item["relative_path"]
        if item["existed"]:
            restore_backup_file(transaction_dir / "backup" / item["relative_path"], target)
        else:
            target.unlink(missing_ok=True)


def _recover_incomplete_transactions(book_id: str, paths: BookPaths) -> list[dict[str, Any]]:
    recovered: list[dict[str, Any]] = []
    for transaction_dir in _transaction_dirs(paths):
        journal = _read_transaction_journal(transaction_dir)
        if journal is None:
            _remove_transaction_dir(paths, transaction_dir)
            recovered.append({"operation_id": transaction_dir.name, "action": "discarded_orphaned_staging"})
            continue
        expected_revision = journal["expected_revision"]
        next_revision = journal["next_revision"]
        current_revision = read_project_revision(book_id)
        if current_revision == expected_revision:
            _restore_transaction_targets(paths, transaction_dir, journal)
            action = "rolled_back"
        elif current_revision >= next_revision:
            action = "accepted_committed_snapshot"
        else:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "project_rebuild_recovery_ambiguous",
                    "book_id": book_id,
                    "operation_id": transaction_dir.name,
                    "expected_revision": expected_revision,
                    "next_revision": next_revision,
                    "current_revision": current_revision,
                    "backup_dir": str(transaction_dir / "backup"),
                },
            )
        _remove_transaction_dir(paths, transaction_dir)
        recovered.append({"operation_id": transaction_dir.name, "action": action})
    return recovered


def recover_incomplete_document_v2_transactions(book_id: str) -> list[dict[str, Any]]:
    return _recover_incomplete_transactions(book_id, get_book_paths(book_id))


def get_document_v2_status(book_id: str) -> dict[str, Any]:
    snapshot = inspect_project_snapshot(book_id)
    status = snapshot["status"]
    reader_document = read_reader_cache(book_id, VIEWER_DOCUMENT_CACHE_NAME)
    reader_document_fresh = status["snapshot_current"] and reader_document is not None and is_reader_cache_fresh(
        reader_document,
        cache_version=VIEWER_DOCUMENT_CACHE_VERSION,
        source_mtimes=reader_document_source_mtimes(get_book_paths(book_id)),
        project_revision=status["project_revision"],
    )
    return {
        **status,
        "schema_version": 2,
        "reader_document_cache_fresh": reader_document_fresh,
        "segment_count": len(snapshot["segments"]),
    }


def _segment_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "count": len(items),
        "first_segment_no": int(items[0]["segment_no"]) if items else None,
        "last_segment_no": int(items[-1]["segment_no"]) if items else None,
    }


def _preview_segment(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "segment_no": item.get("segment_no"),
        "segment_uid": item.get("segment_uid"),
        "chapter_title": item.get("chapter_title"),
        "text": str(item.get("text") or "")[:120],
    }


def _compare_segments(current: list[dict[str, Any]], next_items: list[dict[str, Any]]) -> dict[str, Any]:
    current_by_uid = {
        str(item.get("segment_uid")): item
        for item in current
        if isinstance(item.get("segment_uid"), str) and item.get("segment_uid")
    }
    next_by_uid = {
        str(item.get("segment_uid")): item
        for item in next_items
        if isinstance(item.get("segment_uid"), str) and item.get("segment_uid")
    }
    current_uids = set(current_by_uid)
    next_uids = set(next_by_uid)
    kept_uids = current_uids & next_uids
    added_uids = next_uids - current_uids
    removed_uids = current_uids - next_uids
    renumbered_uids = {
        segment_uid
        for segment_uid in kept_uids
        if current_by_uid[segment_uid].get("segment_no") != next_by_uid[segment_uid].get("segment_no")
    }

    removed_items = sorted(
        (current_by_uid[segment_uid] for segment_uid in removed_uids),
        key=lambda item: int(item.get("segment_no") or 0),
    )
    added_items = sorted(
        (next_by_uid[segment_uid] for segment_uid in added_uids),
        key=lambda item: int(item.get("segment_no") or 0),
    )
    renumbered_items = sorted(
        (next_by_uid[segment_uid] for segment_uid in renumbered_uids),
        key=lambda item: int(item.get("segment_no") or 0),
    )

    return {
        "count_delta": len(next_items) - len(current),
        "kept_uid_count": len(kept_uids),
        "added_uid_count": len(added_uids),
        "removed_uid_count": len(removed_uids),
        "renumbered_uid_count": len(renumbered_uids),
        "added_preview": [_preview_segment(item) for item in added_items[:SEGMENT_PREVIEW_LIMIT]],
        "removed_preview": [_preview_segment(item) for item in removed_items[:SEGMENT_PREVIEW_LIMIT]],
        "renumbered_preview": [_preview_segment(item) for item in renumbered_items[:SEGMENT_PREVIEW_LIMIT]],
    }


def _read_segments_for_rebuild(paths: BookPaths) -> list[dict[str, Any]]:
    if paths.document_model_json.is_file():
        return read_segments(paths)
    rows = read_jsonl(paths.segments_jsonl)
    if not rows and paths.segment_manifest_json.exists():
        raise ArtifactReadError(
            f"Restore the missing document and segments before rebuilding: "
            f"{paths.document_model_json}, {paths.segments_jsonl}"
        )
    return rows


def _rebuild_model(book_id: str, paths: BookPaths, segments: list[dict[str, Any]]) -> dict[str, Any]:
    previous = {s["chapter_href"]: s["chapter_uid"] for s in segments if s.get("chapter_href")}
    model = build_document_model(book_id, save=False, previous_chapter_uids=previous)
    # Without the old href mapping, only exact chapter IDs from the EPUB can be verified.
    if segments and not paths.document_model_json.is_file():
        missing = {s["chapter_uid"] for s in segments} - {c.get("chapter_uid") for c in model["reader_chapters"]}
        if missing:
            raise ArtifactReadError(
                f"Restore {paths.document_model_json} to recover chapter_href for chapter_uid={sorted(missing)}"
            )
    return model


def preview_document_v2_rebuild(book_id: str) -> dict[str, Any]:
    load_book(book_id)
    paths = get_book_paths(book_id)
    current_segments = _read_segments_for_rebuild(paths)
    segment_overrides = read_segment_overrides(book_id)
    next_model = _rebuild_model(book_id, paths, current_segments)
    segmentation_settings = load_segmentation_settings(book_id)
    next_segments = build_v2_segments(
        book_id,
        save=False,
        model=next_model,
        previous_segments=current_segments,
        segmentation_settings=segmentation_settings,
        segment_overrides=segment_overrides,
    )
    current_manifest = read_segment_manifest(book_id)
    next_manifest = build_segment_manifest(
        segments=next_segments,
        document_model=next_model,
        segment_overrides=segment_overrides,
        segmentation_settings=segmentation_settings,
    )
    return {
        "status": "ok",
        "schema_version": 2,
        "current": _segment_summary(current_segments),
        "next": _segment_summary(next_segments),
        "diff": _compare_segments(current_segments, next_segments),
        "segmentation": {
            "current": describe_segment_manifest_status(
                current_manifest,
                document_model=next_model,
                segment_count=len(current_segments),
                segment_overrides=segment_overrides,
                segmentation_settings=segmentation_settings,
            ),
            "next": next_manifest,
        },
    }


def validate_existing_identity_dependencies(
    book_id: str,
    paths: BookPaths,
    old_segments: list[dict[str, Any]],
) -> None:
    labels = read_speaker_labels(book_id, require_segment_no=True)
    timeline = read_timeline_for_preservation(book_id)
    audio_files: list[Path] = []
    for audio_path in paths.audio_segments_dir.glob("*.wav"):
        try:
            audio_stat = audio_path.stat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(audio_stat.st_mode):
            audio_files.append(audio_path)

    timeline_items = timeline.get("items", [])
    previous_snapshot = (
        paths.project_state_json, paths.segment_manifest_json, paths.document_model_json,
        paths.segments_jsonl, paths.timeline_json,
    )
    if not old_segments and (
        timeline_items or audio_files or (labels and any(path.exists() for path in previous_snapshot))
    ):
        raise ArtifactReadError(
            "Segments are missing while UID-dependent artifacts still exist: "
            f"segments={paths.segments_jsonl}, labels={paths.speaker_labels_tsv}, "
            f"timeline={paths.timeline_json}, "
            f"audio_count={len(audio_files)}"
        )
    if old_segments and not labels and (timeline_items or audio_files):
        raise ArtifactReadError(
            "Speaker labels are missing while generated timeline/audio artifacts still exist: "
            f"labels={paths.speaker_labels_tsv}, timeline={paths.timeline_json}, "
            f"audio_count={len(audio_files)}"
        )


def _prepare_document_v2_rebuild(
    book_id: str,
    *,
    candidate_segment_overrides: dict[str, Any] | None = None,
    previous_segments_snapshot: list[dict[str, Any]] | None = None,
    current_document_model: dict[str, Any] | None = None,
) -> _PreparedDocumentV2Rebuild:
    paths = get_book_paths(book_id)
    existing_book = read_json(paths.book_json, default=None)
    if not isinstance(existing_book, dict):
        raise UiError(404, f"Book not found: {book_id}", "errors.bookMissing", book_id)
    expected_revision = read_project_revision(book_id)
    if previous_segments_snapshot is not None:
        old_segments = [dict(item) for item in previous_segments_snapshot]
    else:
        old_segments = _read_segments_for_rebuild(paths)
    validate_existing_identity_dependencies(book_id, paths, old_segments)
    segment_overrides = (
        candidate_segment_overrides
        if candidate_segment_overrides is not None
        else read_segment_overrides(book_id)
    )

    model = current_document_model if current_document_model is not None else _rebuild_model(book_id, paths, old_segments)
    segmentation_settings = load_segmentation_settings(book_id)
    segments = build_v2_segments(
        book_id,
        save=False,
        model=model,
        previous_segments=old_segments,
        segmentation_settings=segmentation_settings,
        segment_overrides=segment_overrides,
    )
    segment_manifest = build_segment_manifest(
        segments=segments,
        document_model=model,
        segment_overrides=segment_overrides,
        segmentation_settings=segmentation_settings,
    )
    preservation = build_generated_artifact_preservation_plan(
        book_id,
        old_segments=old_segments,
        new_segments=segments,
    )
    next_project_state = build_next_project_state(
        book_id,
        expected_revision=expected_revision,
        operation="document_v2_rebuild",
    )
    next_revision = int(next_project_state["project_revision"])
    candidate_book = build_book_record_candidate(
        book_id,
        str(existing_book.get("title") or book_id),
        paths=paths,
        existing=existing_book,
        library_stats=build_library_stats_from_document_model(model),
        voice_stats=build_voice_generation_stats(segments, preservation["timeline"]),
        document_model_ready=True,
        segments_ready=bool(segments),
        reader_document_ready=True,
        speaker_labels_ready=True,
        timeline_ready=True,
        has_epub=True,
        character_cast_ready=paths.character_cast_json.exists(),
    )
    if current_document_model is None:
        with zipfile.ZipFile(paths.epub) as epub:
            candidate_book["metadata"]["cover_image"] = find_epub_cover_member(epub)
    flattened_segments = flatten_v2_segment_items(segments)
    reader_spine_paths = [
        str(item.get("path"))
        for item in model.get("spine", [])
        if isinstance(item, dict) and item.get("include_in_reader") and item.get("path")
    ]
    ensure_epub_contents(paths)  # Local unpack cache; a reused document model did not touch it.
    source_html_by_path = load_reader_source_html(paths, reader_spine_paths)
    viewer_payload = build_viewer_payload_candidate(
        book_id=book_id,
        book=candidate_book,
        document_model=model,
        segment_items=flattened_segments,
        source_html_by_path=source_html_by_path,
    )
    reader_document = build_reader_document_candidate(
        book_id=book_id,
        viewer_payload=viewer_payload,
        segment_items=flattened_segments,
        source_html_by_path=source_html_by_path,
        project_revision=next_revision,
        source_mtimes=reader_document_source_mtimes(paths),
    )
    return _PreparedDocumentV2Rebuild(
        book_id=book_id,
        paths=paths,
        expected_revision=expected_revision,
        next_project_state=next_project_state,
        model=model,
        model_changed=current_document_model is None,
        segments=segments,
        segment_manifest=segment_manifest,
        segment_overrides=segment_overrides,
        preservation=preservation,
        book=candidate_book,
        reader_document=reader_document,
    )


def _candidate_artifact_values(prepared: _PreparedDocumentV2Rebuild) -> list[tuple[str, Path, str, Any]]:
    paths = prepared.paths
    model_artifact = [
        ("document_model", paths.document_model_json, "json", prepared.model),
        ("cover", paths.source_dir / "cover.json", "json", {"path": prepared.book["metadata"].get("cover_image")}),
    ] if prepared.model_changed else []
    return [
        *model_artifact,
        ("segment_overrides", paths.segment_overrides_json, "json", prepared.segment_overrides),
        ("segments", paths.segments_jsonl, "jsonl", stored_segments(prepared.segments)),
        ("segment_manifest", paths.segment_manifest_json, "json", prepared.segment_manifest),
        (
            "speaker_labels",
            paths.speaker_labels_tsv,
            "text",
            serialize_speaker_labels(prepared.preservation["speaker_labels"]),
        ),
        ("timeline", paths.timeline_json, "json", encode_timeline(prepared.preservation["timeline"])),
        ("book", paths.book_json, "json", stored_book_record(prepared.book)),
        ("project_state", paths.project_state_json, "json", prepared.next_project_state),
    ]


def _write_staged_artifact(path: Path, artifact_kind: str, value: Any) -> None:
    if artifact_kind == "json":
        write_json(path, value)
    elif artifact_kind == "jsonl":
        write_jsonl(path, value)
    elif artifact_kind == "text":
        write_text_atomic(path, str(value), encoding="utf-8")
    else:
        raise ValueError(f"Unsupported staged artifact kind: {artifact_kind}")


def _stage_document_v2_transaction(
    prepared: _PreparedDocumentV2Rebuild,
) -> tuple[Path, list[_StagedArtifact]]:
    paths = prepared.paths
    transaction_dir = _transaction_root(paths) / uuid.uuid4().hex
    artifacts: list[_StagedArtifact] = []
    try:
        for name, target, artifact_kind, value in _candidate_artifact_values(prepared):
            relative_path = target.relative_to(paths.project_dir)
            staged = transaction_dir / "stage" / relative_path
            backup = transaction_dir / "backup" / relative_path
            _write_staged_artifact(staged, artifact_kind, value)
            existed = target.exists()
            if existed:
                ensure_dir(backup.parent)
                shutil.copy2(target, backup)
            artifacts.append(
                _StagedArtifact(
                    name=name,
                    target=target,
                    staged=staged,
                    backup=backup,
                    existed=existed,
                )
            )
        write_json(
            transaction_dir / TRANSACTION_JOURNAL_NAME,
            {
                "schema_version": TRANSACTION_SCHEMA_VERSION,
                "status": "prepared",
                "book_id": prepared.book_id,
                "expected_revision": prepared.expected_revision,
                "next_revision": int(prepared.next_project_state["project_revision"]),
                "targets": [
                    {
                        "name": artifact.name,
                        "relative_path": artifact.target.relative_to(paths.project_dir).as_posix(),
                        "existed": artifact.existed,
                    }
                    for artifact in artifacts
                ],
            },
        )
        return transaction_dir, artifacts
    except BaseException:
        if transaction_dir.exists():
            _remove_transaction_dir(paths, transaction_dir)
        raise


def _replace_staged_file(staged: Path, target: Path) -> None:
    ensure_dir(target.parent)
    replace_with_retry(staged, target)


def _commit_document_v2_transaction(
    prepared: _PreparedDocumentV2Rebuild,
    transaction_dir: Path,
    artifacts: list[_StagedArtifact],
) -> None:
    require_project_revision(prepared.book_id, prepared.expected_revision)
    journal = _read_transaction_journal(transaction_dir)
    try:
        for artifact in artifacts:
            _replace_staged_file(artifact.staged, artifact.target)
    except BaseException as commit_error:
        try:
            _restore_transaction_targets(prepared.paths, transaction_dir, journal)
            _remove_transaction_dir(prepared.paths, transaction_dir)
        except BaseException as rollback_error:
            raise RuntimeError(
                f"Document-v2 commit failed and rollback could not complete. "
                f"Backup retained at {transaction_dir / 'backup'}: {rollback_error}"
            ) from commit_error
        raise
    try:
        _remove_transaction_dir(prepared.paths, transaction_dir)
    except OSError as exc:
        logger.warning(
            "Committed document-v2 but could not remove transaction journal book_id=%s dir=%s error=%s",
            prepared.book_id,
            transaction_dir,
            exc,
        )


def _cleanup_committed_audio(prepared: _PreparedDocumentV2Rebuild) -> dict[str, Any]:
    try:
        return cleanup_audio_segments_for_removed_uids(
            prepared.book_id,
            set(prepared.preservation["stale_audio_uids"]),
        )
    except OSError as exc:
        logger.warning(
            "Document-v2 committed but obsolete audio cleanup failed book_id=%s error=%s",
            prepared.book_id,
            exc,
        )
        return {"deleted_audio_files": 0, "cleanup_error": str(exc)}


def _build_bootstrap_result(
    *,
    model: dict[str, Any],
    segments: list[dict[str, Any]],
    reader_document: dict[str, Any],
    preservation: dict[str, Any],
    status: dict[str, Any],
) -> dict[str, Any]:
    return {
        "status": "ok",
        "schema_version": 2,
        "project_revision": status.get("project_revision"),
        "document_model": {
            "spine_count": len(model.get("spine", [])),
            "reader_spine_count": sum(1 for item in model.get("spine", []) if item.get("include_in_reader")),
            "segment_spine_count": sum(1 for item in model.get("spine", []) if item.get("include_in_segments")),
        },
        "segments": {
            "count": len(segments),
            "first_segment_no": int(segments[0]["segment_no"]) if segments else None,
            "last_segment_no": int(segments[-1]["segment_no"]) if segments else None,
        },
        "reader_document": {
            "cache_version": reader_document.get("_cache_version"),
            "position_scheme": reader_document.get("position_scheme"),
            "section_count": len(reader_document.get("sections", [])),
        },
        "preservation": preservation,
        "v2": status,
    }


def _progress(current: int, *, total: int = 100) -> dict[str, Any]:
    return {"type": "progress", "current": current, "completed": current, "total": total}


def _bootstrap_document_v2_events(
    book_id: str,
    *,
    candidate_segment_overrides: dict[str, Any] | None = None,
    previous_segments_snapshot: list[dict[str, Any]] | None = None,
    current_document_model: dict[str, Any] | None = None,
    operation_lock_acquired: bool = False,
) -> Iterator[dict[str, Any]]:
    started_at = time.perf_counter()
    yield {"type": "started", "total": 100}
    operation_context = (
        nullcontext()
        if operation_lock_acquired
        else acquire_project_operation(book_id, "document_v2_rebuild", blocking=False)
    )
    with operation_context:
        yield {"type": "phase", "phase": "loading", "ui": {"code": "generation.loading", "params": []}, "message": "프로젝트 확인 중", "total": 100}
        load_book(book_id)
        paths = get_book_paths(book_id)
        recovered = recover_incomplete_document_v2_transactions(book_id)
        yield _progress(10)

        yield {
            "type": "phase",
            "phase": "preparing",
            "message": "새 프로젝트 snapshot 계산 및 검증 중",
            "ui": {"code": "generation.preparing", "params": []},
            "total": 100,
        }
        prepared = _prepare_document_v2_rebuild(
            book_id,
            candidate_segment_overrides=candidate_segment_overrides,
            previous_segments_snapshot=previous_segments_snapshot,
            current_document_model=current_document_model,
        )
        yield _progress(70)

        # There are deliberately no yield points between staging and the final
        # project_state replacement. A disconnected stream cannot pause a
        # partially committed snapshot.
        yield {
            "type": "phase",
            "phase": "committing",
            "message": "검증된 snapshot 교체 중",
            "ui": {"code": "generation.committing", "params": []},
            "total": 100,
        }
        transaction_dir, artifacts = _stage_document_v2_transaction(prepared)
        _commit_document_v2_transaction(prepared, transaction_dir, artifacts)
        # Derived local data is outside the synced snapshot transaction. A failed
        # cache write leaves a valid snapshot; the next reader request rebuilds it.
        write_reader_cache(book_id, VIEWER_DOCUMENT_CACHE_NAME, prepared.reader_document)
        audio_result = _cleanup_committed_audio(prepared)
        preservation_result = {
            **prepared.preservation["result"],
            "audio": audio_result,
        }
        status = get_document_v2_status(book_id)
        yield _progress(98)

        elapsed_sec = time.perf_counter() - started_at
        logger.info(
            "Document v2 bootstrap finished book_id=%s revision=%s segments=%s recovered=%s elapsed=%.3fs",
            book_id,
            status.get("project_revision"),
            len(prepared.segments),
            len(recovered),
            elapsed_sec,
        )
        yield {
            "type": "complete",
            "result": {
                **_build_bootstrap_result(
                    model=prepared.model,
                    segments=prepared.segments,
                    reader_document=prepared.reader_document,
                    preservation=preservation_result,
                    status=status,
                ),
                "recovered_transactions": recovered,
            },
        }


def bootstrap_document_v2(
    book_id: str,
    *,
    candidate_segment_overrides: dict[str, Any] | None = None,
    previous_segments_snapshot: list[dict[str, Any]] | None = None,
    current_document_model: dict[str, Any] | None = None,
    operation_lock_acquired: bool = False,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Rebuild and commit the snapshot; returns only after project_state carries the new revision.

    ``current_document_model`` skips EPUB re-extraction when only segment inputs changed
    (manual splits against a current snapshot): the stored model is reused and not rewritten.
    """
    result: dict[str, Any] | None = None
    for event in _bootstrap_document_v2_events(
        book_id,
        candidate_segment_overrides=candidate_segment_overrides,
        previous_segments_snapshot=previous_segments_snapshot,
        current_document_model=current_document_model,
        operation_lock_acquired=operation_lock_acquired,
    ):
        if on_event is not None:
            on_event(event)
        if event.get("type") == "complete":
            result = event["result"]
    if result is None:
        raise RuntimeError(f"Document-v2 bootstrap completed without a result: {book_id}")
    return result


def stream_bootstrap_document_v2(book_id: str) -> Iterator[str]:
    try:
        yield from (emit_json_line(event) for event in _bootstrap_document_v2_events(book_id))
    except Exception as exc:
        logger.exception("Document v2 bootstrap streaming failed for book_id=%s", book_id)
        ui = error_message(exc) if isinstance(exc, HTTPException) else {}
        yield emit_json_line({"type": "error", "message": f"{type(exc).__name__}: {exc}", **ui})
