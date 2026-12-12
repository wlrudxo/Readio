from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi import HTTPException

from .project_service import get_book_paths, normalize_book_id
from ..utils.files import ArtifactReadError, read_json


PROJECT_STATE_SCHEMA_VERSION = 1

_LOCKS_GUARD = threading.Lock()
_PROJECT_LOCKS: dict[str, threading.Lock] = {}
_ACTIVE_OPERATIONS: dict[str, str] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_lock(book_id: str) -> tuple[str, threading.Lock]:
    normalized_book_id = normalize_book_id(book_id)
    with _LOCKS_GUARD:
        lock = _PROJECT_LOCKS.setdefault(normalized_book_id, threading.Lock())
    return normalized_book_id, lock


@contextmanager
def acquire_project_operation(
    book_id: str,
    operation: str,
    *,
    blocking: bool = False,
) -> Iterator[None]:
    normalized_book_id, lock = _project_lock(book_id)
    acquired = lock.acquire(blocking=blocking)
    if not acquired:
        with _LOCKS_GUARD:
            active_operation = _ACTIVE_OPERATIONS.get(normalized_book_id)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "project_operation_in_progress",
                "message": "Another project mutation is already running for this book.",
                "book_id": normalized_book_id,
                "requested_operation": str(operation),
                "active_operation": active_operation,
            },
        )

    with _LOCKS_GUARD:
        _ACTIVE_OPERATIONS[normalized_book_id] = str(operation)
    try:
        yield
    finally:
        with _LOCKS_GUARD:
            _ACTIVE_OPERATIONS.pop(normalized_book_id, None)
        lock.release()


def read_project_state(book_id: str) -> dict[str, Any]:
    path = get_book_paths(book_id).project_state_json
    exists = path.exists()
    payload = read_json(path, default=None)
    if not exists:
        return {
            "schema_version": PROJECT_STATE_SCHEMA_VERSION,
            "project_revision": 0,
            "updated_at": None,
            "last_operation": None,
        }
    if not isinstance(payload, dict):
        raise ArtifactReadError(f"Project state must be a JSON object: {path}")
    if payload.get("schema_version") != PROJECT_STATE_SCHEMA_VERSION:
        raise ArtifactReadError(
            f"Unsupported project state schema at {path}: {payload.get('schema_version')!r}"
        )
    revision = payload.get("project_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ArtifactReadError(f"Invalid project revision at {path}: {revision!r}")
    return {
        **payload,
        "project_revision": revision,
    }


def read_project_revision(book_id: str) -> int:
    return int(read_project_state(book_id)["project_revision"])


def require_project_revision(book_id: str, expected_revision: int) -> int:
    current_revision = read_project_revision(book_id)
    if current_revision != int(expected_revision):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "project_revision_changed",
                "message": "The project changed while the operation was being prepared.",
                "book_id": normalize_book_id(book_id),
                "expected_revision": int(expected_revision),
                "current_revision": current_revision,
            },
        )
    return current_revision


def build_next_project_state(
    book_id: str,
    *,
    expected_revision: int,
    operation: str,
) -> dict[str, Any]:
    require_project_revision(book_id, expected_revision)
    return {
        "schema_version": PROJECT_STATE_SCHEMA_VERSION,
        "project_revision": int(expected_revision) + 1,
        "updated_at": _now_iso(),
        "last_operation": str(operation),
    }
