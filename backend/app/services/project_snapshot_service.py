from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from .document_model_service import epub_matches_document
from .project_service import BookPaths, get_book_paths
from .project_state_service import read_project_revision
from .segmentation_ruleset_service import (
    SEGMENTATION_SETTINGS_FILE,
    describe_segment_manifest_status,
    load_segmentation_settings,
    read_segment_manifest,
)
from .segment_override_service import read_segment_overrides
from ..utils.files import file_stat_signature, read_json
from ..utils.jsonl import read_jsonl
from .segment_v2_service import hydrate_segments


DOCUMENT_V2_TRANSACTION_ROOT_NAME = ".document_v2_transactions"

SNAPSHOT_CACHE_MAX_BOOKS = 4
_snapshot_cache: OrderedDict[str, tuple[tuple[Any, ...], dict[str, Any]]] = OrderedDict()
_snapshot_cache_lock = threading.RLock()


def _snapshot_signature(paths: BookPaths) -> tuple[Any, ...]:
    return (
        file_stat_signature(paths.book_json),
        file_stat_signature(paths.epub),
        file_stat_signature(paths.project_state_json),
        file_stat_signature(paths.document_model_json),
        file_stat_signature(paths.segments_jsonl),
        file_stat_signature(paths.segment_manifest_json),
        file_stat_signature(paths.segments_dir / SEGMENTATION_SETTINGS_FILE),
        file_stat_signature(paths.segment_overrides_json),
        file_stat_signature(document_v2_transaction_root(paths)),
    )


def document_v2_transaction_root(paths: BookPaths) -> Path:
    return paths.project_dir / DOCUMENT_V2_TRANSACTION_ROOT_NAME


def document_v2_transaction_dirs(paths: BookPaths) -> list[Path]:
    root = document_v2_transaction_root(paths)
    return sorted(path for path in root.iterdir() if path.is_dir()) if root.is_dir() else []


def inspect_project_snapshot(book_id: str) -> dict[str, Any]:
    """Read the document/segment snapshot and decide whether it is current.

    Current means: no rebuild is half-committed, and the segment manifest's input
    stamp matches the current rules, document model, and manual splits.
    """
    paths = get_book_paths(book_id)
    cache_key = str(paths.project_dir)
    signature = _snapshot_signature(paths)
    with _snapshot_cache_lock:
        cached = _snapshot_cache.get(cache_key)
        if cached is not None and cached[0] == signature:
            _snapshot_cache.move_to_end(cache_key)
            return dict(cached[1])
        _snapshot_cache.pop(cache_key, None)

    book = read_json(paths.book_json, default=None)
    if book is None:
        raise UiError(404, f"Book not found: {book_id}", "errors.bookMissing", book_id)
    document_model = read_json(paths.document_model_json, default=None)
    segments = read_jsonl(paths.segments_jsonl)
    segment_manifest = read_segment_manifest(book_id)
    segment_overrides = read_segment_overrides(book_id)

    problems: list[str] = []
    if document_v2_transaction_dirs(paths):
        problems.append("incomplete_rebuild_transaction")
    if document_model is None or not segments:
        problems.append("segments_missing")
        segmentation = {"status": "unknown", "mismatches": ["segments_missing"]}
    else:
        if not epub_matches_document(paths, document_model):
            problems.append("epub_changed")
        segments = hydrate_segments(segments, document_model)
        segmentation = describe_segment_manifest_status(
            segment_manifest, document_model=document_model, segment_overrides=segment_overrides,
            segmentation_settings=load_segmentation_settings(book_id),
            segment_count=len(segments),
        )
        problems.extend(segmentation["mismatches"])

    snapshot = {
        "status": {
            "book_id": paths.project_dir.name,
            "project_revision": read_project_revision(book_id),
            "snapshot_current": not problems,
            "problems": problems,
            "segmentation": segmentation,
        },
        "book": book,
        "document_model": document_model,
        "segments": segments,
        "segment_manifest": segment_manifest,
        "segment_overrides": segment_overrides,
    }
    with _snapshot_cache_lock:
        _snapshot_cache[cache_key] = (signature, snapshot)
        _snapshot_cache.move_to_end(cache_key)
        while len(_snapshot_cache) > SNAPSHOT_CACHE_MAX_BOOKS:
            _snapshot_cache.popitem(last=False)
    return dict(snapshot)


def require_current_project_snapshot(book_id: str) -> dict[str, Any]:
    snapshot = inspect_project_snapshot(book_id)
    status = snapshot["status"]
    if status["snapshot_current"]:
        return snapshot
    raise HTTPException(
        status_code=409,
        detail={
            "code": "document_v2_rebuild_required",
            "message": describe_snapshot_failure(status),
            "ui": {"code": "library.stale", "params": [", ".join(status["problems"])]},
            "book_id": status["book_id"],
            "problems": status["problems"],
            "action": f"POST /books/{status['book_id']}/document-v2/bootstrap/stream",
        },
    )


def describe_snapshot_failure(status: dict[str, Any]) -> str:
    return (
        f"프로젝트 세그먼트가 현재 입력과 맞지 않습니다 ({', '.join(status['problems'])}). "
        "프로젝트 탭에서 '세그먼트 구조 재구성'을 실행하세요."
    )
