from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .project_service import BookPaths, get_book_paths
from ..utils.files import file_stat_signature, ArtifactReadError, read_json, write_json


logger = logging.getLogger(__name__)

READER_CACHE_MAX_ENTRIES = 4
_memory_cache: OrderedDict[str, tuple[tuple[int, int], dict[str, Any]]] = OrderedDict()
_memory_cache_lock = threading.RLock()


def _remember(cache_path: Path, signature: tuple[int, int], payload: dict[str, Any]) -> None:
    with _memory_cache_lock:
        _memory_cache[str(cache_path)] = (signature, payload)
        _memory_cache.move_to_end(str(cache_path))
        while len(_memory_cache) > READER_CACHE_MAX_ENTRIES:
            _memory_cache.popitem(last=False)


def reader_document_cache_path(book_id: str, cache_name: str) -> Path:
    return get_book_paths(book_id).runtime_cache_dir / cache_name


def invalidate_reader_cache(book_id: str, cache_name: str) -> None:
    cache_path = reader_document_cache_path(book_id, cache_name)
    with _memory_cache_lock:
        _memory_cache.pop(str(cache_path), None)
    try:
        cache_path.unlink()
    except FileNotFoundError:
        pass


def reader_document_source_mtimes(paths: BookPaths) -> dict[str, int | None]:
    source_paths = {
        "epub": paths.epub,
        "document_model": paths.document_model_json,
        "segments": paths.segments_jsonl,
    }
    mtimes: dict[str, int | None] = {}
    for key, path in source_paths.items():
        try:
            mtimes[key] = path.stat().st_mtime_ns
        except OSError:
            mtimes[key] = None
    return mtimes


def is_reader_cache_fresh(
    cached: dict[str, Any],
    *,
    cache_version: int,
    source_mtimes: dict[str, int | None],
    project_revision: int | None = None,
) -> bool:
    if cached.get("_cache_version") != cache_version:
        return False
    if project_revision is None:
        return cached.get("_source_mtimes") == source_mtimes
    cached_mtimes = cached.get("_source_mtimes")
    cached_epub_mtime = cached_mtimes.get("epub") if isinstance(cached_mtimes, dict) else None
    return (
        cached.get("project_revision") == int(project_revision)
        and cached_epub_mtime == source_mtimes.get("epub")
    )


def read_reader_cache(book_id: str, cache_name: str) -> dict[str, Any] | None:
    cache_path = reader_document_cache_path(book_id, cache_name)
    signature = file_stat_signature(cache_path)
    if signature is not None:
        with _memory_cache_lock:
            entry = _memory_cache.get(str(cache_path))
            if entry is not None and entry[0] == signature:
                _memory_cache.move_to_end(str(cache_path))
                return entry[1]
    with _memory_cache_lock:
        _memory_cache.pop(str(cache_path), None)
    try:
        cached = read_json(cache_path, default=None)
    except ArtifactReadError as exc:
        logger.warning(
            "Ignoring unreadable derived reader cache book_id=%s cache=%s error=%s",
            book_id,
            cache_path,
            exc,
        )
        return None
    if not isinstance(cached, dict):
        return None
    if signature is not None and file_stat_signature(cache_path) == signature:
        _remember(cache_path, signature, cached)
    return cached


def write_reader_cache(book_id: str, cache_name: str, payload: dict[str, Any]) -> None:
    cache_path = reader_document_cache_path(book_id, cache_name)
    write_json(cache_path, payload)
    signature = file_stat_signature(cache_path)
    if signature is not None:
        _remember(cache_path, signature, payload)
