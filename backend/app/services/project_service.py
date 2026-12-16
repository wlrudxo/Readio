from __future__ import annotations

import os
import re
import shutil
import stat
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import LOCAL_PROJECT_WORKSPACE_ROOT, PROJECTS_DIR
from ..utils.files import copy_if_present, ensure_dir, read_json, write_json


def normalize_book_id(value: str) -> str:
    normalized = re.sub(r"[^\w-]+", "-", value.strip(), flags=re.UNICODE).strip("-").lower()
    if not normalized:
        raise HTTPException(status_code=400, detail="Invalid book id")
    return normalized


def get_project_dir(book_id: str) -> Path:
    from .listening_library_service import is_package_entry
    if is_package_entry(book_id):
        raise UiError(
            403,
            "This is a listening package; production data cannot be accessed or modified",
            "errors.packageLocked",
        )
    return PROJECTS_DIR / normalize_book_id(book_id)


@dataclass(frozen=True)
class BookPaths:
    project_dir: Path
    book_json: Path
    project_state_json: Path
    source_dir: Path
    epub_contents_dir: Path
    metadata_dir: Path
    segments_dir: Path
    runtime_cache_dir: Path
    workspace_dir: Path
    epub: Path
    document_model_json: Path
    viewer_document_cache_json: Path
    cover_thumbnail: Path
    character_cast_json: Path
    ai_context_txt: Path
    ai_context_md: Path
    labeling_notes_md: Path
    tts_rules_json: Path
    segments_jsonl: Path
    segment_manifest_json: Path
    segment_overrides_json: Path
    speaker_labels_tsv: Path
    timeline_json: Path
    audio_segments_dir: Path

    @cached_property
    def cover_member(self) -> str | None:
        return read_json(self.source_dir / "cover.json", default={}).get("path")

    @property
    def cover_image(self) -> Path | None:
        return self.epub_contents_dir / self.cover_member if self.cover_member else None

    @property
    def cover_version(self) -> str | None:
        if not self.cover_member:
            return None
        try:
            info = self.epub.stat()
        except FileNotFoundError:
            return None
        return f"{info.st_mtime_ns}-{info.st_size}"


def get_book_paths(book_id: str) -> BookPaths:
    project_dir = get_project_dir(book_id)
    workspace_dir = LOCAL_PROJECT_WORKSPACE_ROOT / normalize_book_id(book_id)
    runtime_cache_dir = workspace_dir / "cache"
    return BookPaths(
        project_dir=project_dir,
        book_json=project_dir / "book.json",
        project_state_json=project_dir / "project_state.json",
        source_dir=project_dir / "source",
        epub_contents_dir=workspace_dir / "epub_contents",
        metadata_dir=project_dir / "metadata",
        segments_dir=project_dir / "segments",
        runtime_cache_dir=runtime_cache_dir,
        workspace_dir=workspace_dir,
        epub=project_dir / "source" / "original.epub",
        document_model_json=project_dir / "source" / "document_model.json.gz",
        viewer_document_cache_json=runtime_cache_dir / "viewer_document.json.gz",
        cover_thumbnail=runtime_cache_dir / "cover_thumbnail.jpg",
        character_cast_json=project_dir / "metadata" / "character_cast.json",
        ai_context_txt=project_dir / "metadata" / "ai_context.txt",
        ai_context_md=project_dir / "metadata" / "ai_context.md",
        labeling_notes_md=project_dir / "metadata" / "labeling_notes.md",
        tts_rules_json=project_dir / "metadata" / "tts_rules.json",
        segments_jsonl=project_dir / "segments" / "segments.jsonl.gz",
        segment_manifest_json=project_dir / "segments" / "segment_manifest.json",
        segment_overrides_json=project_dir / "segments" / "segment_overrides.json",
        speaker_labels_tsv=project_dir / "segments" / "speaker_labels.tsv",
        timeline_json=project_dir / "timeline.json.gz",
        audio_segments_dir=workspace_dir / "audio" / "segments",
    )


def ensure_project_dirs(book_id: str) -> BookPaths:
    paths = get_book_paths(book_id)
    ensure_dir(paths.project_dir)
    ensure_dir(paths.source_dir)
    ensure_dir(paths.metadata_dir)
    ensure_dir(paths.segments_dir)
    ensure_dir(paths.runtime_cache_dir)
    ensure_dir(paths.audio_segments_dir)
    return paths


def _has_file_content(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def build_library_stats_from_document_model(document_model: dict[str, Any] | None) -> dict[str, Any]:
    document_model = document_model or {}
    spine = document_model.get("spine", [])
    toc = document_model.get("toc", [])
    character_count = 0
    for spine_item in spine:
        for block in spine_item.get("blocks", []):
            if block.get("content_kind") == "text":
                character_count += len(re.sub(r"\s+", "", str(block.get("text") or "")))

    return {
        "character_count": character_count or None,
        "chapter_count": len(toc) or None,
        "extract_progress_percent": 100 if document_model.get("schema_version") == 2 else 0,
    }


def build_voice_generation_stats(
    segment_items: list[dict[str, Any]],
    timeline: dict[str, Any],
) -> dict[str, Any]:
    tts_segment_uids = {item["segment_uid"] for item in segment_items if item["text_kind"] != "scene_break"}
    generated_segment_uids = {item["segment_uid"] for item in timeline["items"]}

    return voice_counts(len(tts_segment_uids), len(tts_segment_uids & generated_segment_uids))


def voice_counts(total_count: int, generated_count: int) -> dict[str, Any]:
    return {
        "voice_generated_count": generated_count,
        "voice_total_count": total_count,
        "voice_generation_percent": round((generated_count / total_count) * 100, 1) if total_count else 0,
    }


def shelf_status(paths: BookPaths) -> dict[str, bool]:
    return {
        "has_epub": paths.epub.is_file(),
        "document_model_v2_ready": _has_file_content(paths.document_model_json),
        "segments_v2_ready": _has_file_content(paths.segments_jsonl),
        "speaker_labels_ready": paths.speaker_labels_tsv.is_file(),
        "timeline_ready": paths.timeline_json.is_file(),
    }


def build_book_record_candidate(
    book_id: str,
    title: str,
    *,
    paths: BookPaths,
    existing: dict[str, Any],
    library_stats: dict[str, Any] | None = None,
    voice_stats: dict[str, Any] | None = None,
    document_model_ready: bool,
    segments_ready: bool,
    reader_document_ready: bool,
    speaker_labels_ready: bool,
    timeline_ready: bool,
    has_epub: bool,
    character_cast_ready: bool,
) -> dict[str, Any]:
    metadata = existing.get("metadata") or {}
    existing_library = existing.get("library") or {}
    library_stats = library_stats or {
        "character_count": existing_library.get("character_count"),
        "chapter_count": existing_library.get("chapter_count"),
    }
    if voice_stats is None:
        voice_stats = {
            "voice_generated_count": existing_library.get("voice_generated_count"),
            "voice_total_count": existing_library.get("voice_total_count"),
            "voice_generation_percent": existing_library.get("voice_generation_percent"),
        }
    library_stats = {
        **library_stats,
        **voice_stats,
        "extract_progress_percent": 100 if document_model_ready else 0,
    }
    display_metadata = {
        **metadata,
        "character_count": library_stats.get("character_count"),
        "cover_image": paths.cover_member,
    }
    return {
        "id": normalize_book_id(book_id),
        "imported_at": existing.get("imported_at"),
        "cover_version": paths.cover_version,
        "title": title,
        "favorite": bool(existing.get("favorite")),
        "metadata": display_metadata,
        "library": {
            "author": metadata.get("author"),
            **library_stats,
        },
        "status": {
            "has_epub": bool(has_epub),
            "document_model_v2_ready": bool(document_model_ready),
            "character_cast_ready": bool(character_cast_ready),
            "segments_ready": bool(segments_ready),
            "segments_v2_ready": bool(segments_ready),
            "reader_document_v2_ready": bool(reader_document_ready),
            "speaker_labels_ready": bool(speaker_labels_ready),
            "timeline_ready": bool(timeline_ready),
        },
    }


STORED_LIBRARY_FIELDS = ("character_count", "chapter_count")


def stored_book_record(book: dict[str, Any]) -> dict[str, Any]:
    """book.json keeps identity, user metadata, and text stats; status, paths, and voice stats are derived on read."""
    return {
        "id": book["id"],
        **({"imported_at": book["imported_at"]} if book.get("imported_at") else {}),
        "title": book["title"],
        "favorite": bool(book.get("favorite")),
        "metadata": {
            key: value for key, value in book.get("metadata", {}).items()
            if key not in ("character_count", "cover_image")
        },
        "library": {key: book["library"][key] for key in STORED_LIBRARY_FIELDS if key in book.get("library", {})},
    }


def build_book_record(paths: BookPaths, existing: dict[str, Any]) -> dict[str, Any]:
    status = shelf_status(paths)
    return build_book_record_candidate(
        existing["id"],
        existing.get("title") or existing["id"],
        paths=paths,
        existing=existing,
        document_model_ready=status["document_model_v2_ready"],
        segments_ready=status["segments_v2_ready"],
        reader_document_ready=_has_file_content(paths.viewer_document_cache_json),
        speaker_labels_ready=status["speaker_labels_ready"],
        timeline_ready=status["timeline_ready"],
        has_epub=status["has_epub"],
        character_cast_ready=paths.character_cast_json.exists(),
    )


def save_book_record(book_id: str, title: str) -> dict[str, Any]:
    from .listening_library_service import now_iso

    paths = ensure_project_dirs(book_id)
    book = build_book_record(paths, {"id": book_id, "title": title, "imported_at": now_iso()})
    write_json(paths.book_json, stored_book_record(book))
    return book


def load_book(book_id: str) -> dict[str, Any]:
    paths = get_book_paths(book_id)
    book = read_json(paths.book_json)
    if not book:
        raise UiError(404, f"Book not found: {book_id}", "errors.bookMissing", book_id)
    return build_book_record(paths, book)


def project_ids() -> list[str]:
    ensure_dir(PROJECTS_DIR)
    with os.scandir(PROJECTS_DIR) as entries:
        # NTFS returns creation time with the directory listing. This only prioritizes
        # reads. The UI orders the final shelf by recorded import time.
        directories = [entry for entry in entries if entry.is_dir()]
        directories.sort(key=lambda entry: entry.stat().st_ctime_ns, reverse=True)
        return [entry.name for entry in directories]


def list_books(book_ids: list[str] | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for book_id in sorted(project_ids()) if book_ids is None else book_ids:
        paths = get_book_paths(book_id)
        book = read_json(paths.book_json)
        if book:
            library = book.get("library", {})
            metadata = book.get("metadata", {})
            items.append({
                "id": book["id"], "title": book.get("title") or book["id"],
                "source_kind": "project", "can_produce": True,
                "imported_at": book.get("imported_at"), "favorite": bool(book.get("favorite")),
                "metadata": {**metadata, "cover_image": paths.cover_member},
                "cover_version": paths.cover_version,
                "library": {key: library.get(key) for key in STORED_LIBRARY_FIELDS},
            })
    return items


def create_book(
    *,
    book_id: str,
    title: str,
    source_epub: str | None = None,
    character_cast_json: str | None = None,
    speaker_labels_tsv: str | None = None,
) -> dict[str, Any]:
    normalized_id = normalize_book_id(book_id)
    from .project_state_service import acquire_project_operation

    with acquire_project_operation(normalized_id, "create_book"):
        project_dir = get_project_dir(normalized_id)
        workspace_dir = LOCAL_PROJECT_WORKSPACE_ROOT / normalized_id
        if project_dir.exists() and any(p.is_file() for p in project_dir.rglob("*")):
            raise UiError(409, f"Book already exists: {normalized_id}", "errors.bookExists", normalized_id)
        if workspace_dir.exists():
            for entry in workspace_dir.iterdir():
                if entry.name in {"cache", "epub_contents", "epub_contents.json"}:
                    continue
                if entry.is_file() or any(p.is_file() for p in entry.rglob("*")):
                    raise UiError(409, f"Local production data exists: {entry}", "errors.dataExists", entry)

        paths = ensure_project_dirs(normalized_id)
        try:
            if source_epub:
                from .extract_service import prepare_epub_source

                copy_if_present(Path(source_epub), paths.epub)
                prepare_epub_source(paths.epub, paths.source_dir / "cover.json")
                # An explicitly imported book may reuse an ID with only local caches left.
                # copy2 preserves timestamps, so the previous EPUB can have identical stats.
                (paths.workspace_dir / "epub_contents.json").unlink(missing_ok=True)
                (paths.runtime_cache_dir / "epub_identity.json").unlink(missing_ok=True)
            if character_cast_json:
                copy_if_present(Path(character_cast_json), paths.character_cast_json)
            if speaker_labels_tsv:
                copy_if_present(Path(speaker_labels_tsv), paths.speaker_labels_tsv)
            return save_book_record(normalized_id, title)
        except Exception:
            cleanup_failed_import(paths)
            raise


def cleanup_failed_import(paths: BookPaths, *, new_workspace: bool = False) -> None:
    # The import started with no project files. Never remove a whole workspace
    # or a recording/journal that arrived while the EPUB was being parsed.
    for path in (
        paths.epub, paths.source_dir / "cover.json", paths.character_cast_json,
        paths.speaker_labels_tsv, paths.book_json, paths.project_state_json,
        paths.document_model_json, paths.segments_jsonl, paths.segment_overrides_json,
        paths.segment_manifest_json, paths.timeline_json,
    ):
        path.unlink(missing_ok=True)
    if new_workspace:
        _delete_project_dir(paths.epub_contents_dir)
        _delete_project_dir(paths.runtime_cache_dir)
        (paths.workspace_dir / "epub_contents.json").unlink(missing_ok=True)
    for directory in (paths.source_dir, paths.metadata_dir, paths.segments_dir, paths.project_dir,
                      paths.audio_segments_dir, paths.audio_segments_dir.parent,
                      paths.runtime_cache_dir, paths.workspace_dir):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()


def update_book_metadata(
    book_id: str,
    metadata: dict[str, Any],
    *,
    replace_keys: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Merge ``metadata`` into the book; ``replace_keys`` absent from it are removed instead of kept."""
    from .project_state_service import acquire_project_operation

    with acquire_project_operation(book_id, "book_metadata_update", blocking=True):
        paths = get_book_paths(book_id)
        book = load_book(book_id)
        title = str(metadata.get("title") or book.get("title") or book["id"]).strip()
        kept = {key: value for key, value in (book.get("metadata") or {}).items() if key not in replace_keys}
        merged = {
            **book,
            "title": title,
            "metadata": {**kept, **metadata},
        }
        write_json(paths.book_json, stored_book_record(merged))
        return load_book(book_id)


def update_book_favorite(book_id: str, favorite: bool) -> dict[str, Any]:
    from .project_state_service import acquire_project_operation

    with acquire_project_operation(book_id, "book_favorite_update", blocking=True):
        paths = get_book_paths(book_id)
        book = load_book(book_id)
        merged = {
            **book,
            "favorite": bool(favorite),
        }
        write_json(paths.book_json, stored_book_record(merged))
        return load_book(book_id)


def _retry_remove_readonly(func: Any, path: str, exc_info: tuple[type[BaseException], BaseException, Any]) -> None:
    error = exc_info[1]
    if not isinstance(error, PermissionError):
        raise error
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        func(path)
    except OSError as retry_error:
        raise retry_error from error


def _delete_project_dir(project_dir: Path) -> None:
    if not project_dir.exists():
        return
    try:
        shutil.rmtree(project_dir, onerror=_retry_remove_readonly)
    except FileNotFoundError:
        return
    except OSError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "프로젝트 폴더를 삭제하지 못했습니다. "
                    "열려 있는 파일을 닫고 Google Drive 동기화가 끝난 뒤 다시 시도하세요."
                ),
                "ui": {"code": "library.deleteLocked"},
                "project_dir": str(project_dir),
                "error": str(error),
            },
        ) from error


def delete_book(book_id: str) -> dict[str, Any]:
    from .project_state_service import acquire_project_operation

    with acquire_project_operation(book_id, "delete_book"):
        paths = get_book_paths(book_id)
        book = load_book(book_id)
        _delete_project_dir(paths.workspace_dir)
        _delete_project_dir(paths.project_dir)
        return {"id": book["id"], "deleted": True}
