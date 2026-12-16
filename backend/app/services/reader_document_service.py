from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from .epub_chapter_service import CHAPTER_SCHEMA_VERSION
from .reader_dom_anchor_service import (
    build_segments_by_path_block_index,
    build_reader_body_html,
    count_reader_segment_anchors,
    extract_body_inner_html,
)
from .reader_navigation_service import (
    build_document_segment_range,
    build_navigation_target,
    build_reader_navigation_maps,
    build_segment_no_index,
    build_segment_uid_index,
    enrich_chapters_with_target_segments,
)
from .extract_service import (
    _extract_chapter_title,
    _html_to_text,
    ensure_epub_contents,
)
from .reader_cache_service import (
    invalidate_reader_cache,
    is_reader_cache_fresh,
    read_reader_cache,
    reader_document_source_mtimes,
    write_reader_cache,
)
from .project_service import BookPaths, get_book_paths
from .reader_style_service import ReaderStyles
from .project_snapshot_service import require_current_project_snapshot
from .project_state_service import (
    acquire_project_operation,
    read_project_revision,
    require_project_revision,
)
from .segment_service import flatten_v2_segment_items

logger = logging.getLogger(__name__)

VIEWER_DOCUMENT_CACHE_NAME = "viewer_document.json.gz"
VIEWER_DOCUMENT_CACHE_VERSION = 20


def invalidate_reader_document_cache(book_id: str) -> None:
    invalidate_reader_cache(book_id, VIEWER_DOCUMENT_CACHE_NAME)


def load_reader_source_html(paths: BookPaths, spine_paths: list[str]) -> dict[str, str]:
    source_html_by_path: dict[str, str] = {}
    missing_paths: list[str] = []
    for rel_path in spine_paths:
        source_path = paths.epub_contents_dir / rel_path
        if not source_path.exists() or not source_path.is_file():
            missing_paths.append(rel_path)
            continue
        source_html_by_path[rel_path] = source_path.read_text(encoding="utf-8", errors="ignore")
    if missing_paths:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "reader_source_missing",
                "message": "Reader source files are missing. Rebuild document-v2 explicitly.",
                "missing_paths": missing_paths,
            },
        )
    return source_html_by_path


def build_viewer_payload_candidate(
    *,
    book_id: str,
    book: dict[str, Any],
    document_model: dict[str, Any],
    segment_items: list[dict[str, Any]],
    source_html_by_path: Mapping[str, str],
) -> dict[str, Any]:
    if document_model.get("schema_version") != 2:
        raise HTTPException(status_code=409, detail="Unsupported document model schema")

    if document_model.get("chapter_schema_version") != CHAPTER_SCHEMA_VERSION:
        raise UiError(409, "챕터 구조가 구버전입니다. 프로젝트 탭에서 세그먼트 구조 재구성을 실행하세요.", "library.oldChapters")

    chapters = [
        {
            "index": int(entry.get("index", index)),
            "title": entry.get("title"),
            "href": entry.get("href"),
            "path": entry.get("path"),
            "anchor": entry.get("anchor"),
            "block_index": entry["block_index"],
            **({"chapter_uid": entry["chapter_uid"]} if "chapter_uid" in entry else {}),
            **({"source": entry.get("source")} if entry.get("source") else {}),
            **(
                {"reader_chapter_index": entry.get("reader_chapter_index")}
                if entry.get("reader_chapter_index") is not None
                else {}
            ),
        }
        for index, entry in enumerate(document_model.get("reader_chapters", []), start=1)
        if isinstance(entry, dict) and entry.get("path")
    ]
    reader_spine_paths = [
        str(item.get("path"))
        for item in document_model.get("spine", [])
        if item.get("include_in_reader") and item.get("path")
    ]
    reader_spine_roles = {
        str(item.get("path")): str(item.get("role") or "")
        for item in document_model.get("spine", [])
        if item.get("include_in_reader") and item.get("path")
    }
    if not reader_spine_paths:
        raise HTTPException(status_code=409, detail="v2 document model has no reader spine paths")
    if not chapters:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "reader_chapters_missing",
                "message": (
                    "Document model did not provide normalized reader_chapters. "
                    "Rebuild document-v2 so EPUB-specific TOC/spine fallback is resolved before reader export."
                ),
                "book_id": book_id,
                "reader_spine_path_count": len(reader_spine_paths),
            },
        )
    missing_sources = [path for path in reader_spine_paths if path not in source_html_by_path]
    if missing_sources:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "reader_source_missing",
                "message": "Reader source files are missing from the candidate snapshot.",
                "book_id": book_id,
                "missing_paths": missing_sources,
            },
        )

    segment_uid_index = build_segment_uid_index(segment_items)
    segment_no_index = build_segment_no_index(segment_items)
    navigation_maps = build_reader_navigation_maps(
        spine_paths=reader_spine_paths,
        segment_items=segment_items,
    )
    chapters = enrich_chapters_with_target_segments(
        chapters=chapters,
        spine_paths=reader_spine_paths,
        segment_no_index=segment_no_index,
    )

    initial_path = reader_spine_paths[0]
    initial_target_segment_no = navigation_maps["first_segment_by_path"].get(initial_path)
    initial_navigation = build_navigation_target(
        path=initial_path,
        segment_no=initial_target_segment_no,
        segment_no_index=segment_no_index,
    )
    model_metadata = document_model.get("metadata") if isinstance(document_model.get("metadata"), dict) else {}
    candidate_book = {
        **book,
        "metadata": {
            **(book.get("metadata") or {}),
            "author": model_metadata.get("author") or (book.get("metadata") or {}).get("author"),
            "language": model_metadata.get("language") or (book.get("metadata") or {}).get("language"),
            "published": model_metadata.get("published") or (book.get("metadata") or {}).get("published"),
        },
    }
    return {
        "book": candidate_book,
        "chapters": chapters,
        "spine_paths": reader_spine_paths,
        "spine_roles": reader_spine_roles,
        "initial_navigation": initial_navigation,
        "spine_boundaries": navigation_maps["spine_boundaries"],
        "first_segment_by_path_block_index": navigation_maps["first_segment_by_path_block_index"],
        "segment_uid_index": segment_uid_index,
        "segment_no_index": segment_no_index,
        "document_segment_range": build_document_segment_range(
            spine_paths=reader_spine_paths,
            first_segment_by_path=navigation_maps["first_segment_by_path"],
            last_segment_by_path=navigation_maps["last_segment_by_path"],
            first_text_segment_by_path=navigation_maps["first_text_segment_by_path"],
            last_text_segment_by_path=navigation_maps["last_text_segment_by_path"],
        ),
    }


def _load_canonical_viewer_inputs(
    book_id: str,
) -> tuple[BookPaths, dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    snapshot = require_current_project_snapshot(book_id)
    book = snapshot["book"]
    paths = get_book_paths(book_id)
    epub_path = paths.epub
    if not epub_path.exists():
        raise UiError(404, f"EPUB not found: {epub_path}", "errors.epubMissing", epub_path)

    ensure_epub_contents(paths)
    document_model = snapshot["document_model"]
    spine_paths = [
        str(item.get("path"))
        for item in document_model.get("spine", [])
        if item.get("include_in_reader") and item.get("path")
    ]
    segment_items = flatten_v2_segment_items(snapshot["segments"])
    return paths, book, document_model, segment_items, load_reader_source_html(paths, spine_paths)


def ensure_viewer_ready(book_id: str) -> dict:
    _paths, book, document_model, segment_items, source_html_by_path = _load_canonical_viewer_inputs(book_id)
    return build_viewer_payload_candidate(
        book_id=book_id,
        book=book,
        document_model=document_model,
        segment_items=segment_items,
        source_html_by_path=source_html_by_path,
    )


def build_reader_document_candidate(
    *,
    book_id: str,
    viewer_payload: dict[str, Any],
    segment_items: list[dict[str, Any]],
    source_html_by_path: Mapping[str, str],
    project_revision: int,
    source_mtimes: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    spine_paths = list(viewer_payload.get("spine_paths", []))
    chapters = list(viewer_payload.get("chapters", []))
    segments_by_path_block_index = build_segments_by_path_block_index(segment_items)
    spine_roles = viewer_payload.get("spine_roles", {})
    chapter_by_path = {
        str(chapter.get("path")): chapter
        for chapter in chapters
        if isinstance(chapter, dict) and chapter.get("path")
    }

    chapter_ranges: list[tuple[int, dict]] = []
    for chapter in chapters:
        chapter_path = str(chapter.get("path") or "").strip()
        if not chapter_path:
            continue
        try:
            spine_index = spine_paths.index(chapter_path)
        except ValueError:
            continue
        chapter_ranges.append((spine_index, chapter))
    chapter_ranges.sort(key=lambda item: item[0])

    sections: list[dict[str, object]] = []
    styles = ReaderStyles(ensure_epub_contents(get_book_paths(book_id)))
    active_chapter: dict | None = None
    chapter_cursor = 0
    total_segment_anchor_count = 0

    for spine_index, rel_path in enumerate(spine_paths):
        while (
            chapter_cursor < len(chapter_ranges)
            and chapter_ranges[chapter_cursor][0] <= spine_index
        ):
            active_chapter = chapter_ranges[chapter_cursor][1]
            chapter_cursor += 1

        raw = source_html_by_path.get(rel_path)
        if raw is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "reader_source_missing",
                    "message": "Reader source file is missing from the candidate snapshot.",
                    "book_id": book_id,
                    "path": rel_path,
                },
            )
        text = _html_to_text(extract_body_inner_html(raw))
        first_segment_by_path_block_index = viewer_payload.get("first_segment_by_path_block_index", {})
        first_segment_by_block_index = (
            first_segment_by_path_block_index.get(rel_path, {})
            if isinstance(first_segment_by_path_block_index, dict)
            else {}
        )
        body_html = build_reader_body_html(
            raw,
            first_segment_by_block_index=first_segment_by_block_index,
            segments_by_block_index=segments_by_path_block_index.get(rel_path, {}),
        )
        segment_anchor_count = count_reader_segment_anchors(body_html)
        total_segment_anchor_count += segment_anchor_count
        spine_boundary = viewer_payload.get("spine_boundaries", {}).get(rel_path, {})
        section_role = spine_roles.get(rel_path) if isinstance(spine_roles, dict) else None
        section_char_count = len(re.sub(r"\s+", "", text))
        if section_role == "body" and section_char_count > 0 and not spine_boundary.get("hasSegments"):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "reader_segment_contract_missing",
                    "message": (
                        "Reader body section has text but no segment boundary. "
                        "Rebuild document-v2 so document_model, segments, and reader export share one contract."
                    ),
                    "book_id": book_id,
                    "path": rel_path,
                    "role": section_role,
                    "char_count": section_char_count,
                },
            )
        if spine_boundary.get("hasSegments") and segment_anchor_count == 0:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "reader_segment_anchor_missing",
                    "message": (
                        "Reader body section has segment boundary but no DOM segment anchors. "
                        "Rebuild document-v2 so segment block indices match reader export blocks."
                    ),
                    "book_id": book_id,
                    "path": rel_path,
                    "role": section_role,
                    "char_count": section_char_count,
                },
            )
        matched_chapter = chapter_by_path.get(rel_path) or active_chapter
        fallback_title = Path(rel_path).stem.replace("-", " ").replace("_", " ").strip()
        title = (
            str(matched_chapter.get("title")).strip()
            if isinstance(matched_chapter, dict) and matched_chapter.get("title")
            else _extract_chapter_title(raw, fallback_title or f"Section {spine_index + 1}")
        )
        chapter_title = (
            str(matched_chapter.get("title")).strip()
            if isinstance(matched_chapter, dict) and matched_chapter.get("title")
            else title
        )
        chapter_path = (
            str(matched_chapter.get("path")).strip()
            if isinstance(matched_chapter, dict) and matched_chapter.get("path")
            else rel_path
        )
        chapter_index = (
            int(matched_chapter.get("index"))
            if isinstance(matched_chapter, dict) and matched_chapter.get("index") is not None
            else None
        )
        asset_base_path = Path(rel_path).parent.as_posix()
        if asset_base_path == ".":
            asset_base_path = ""

        sections.append(
            {
                "spine_index": spine_index,
                "path": rel_path,
                "role": section_role,
                "title": title,
                "chapter_index": chapter_index,
                "chapter_path": chapter_path,
                "chapter_title": chapter_title,
                "asset_base_path": asset_base_path,
                "char_count": section_char_count,
                "html": styles.wrap(raw, body_html, rel_path),
                "text_preview": text[:300],
            }
        )

    logger.info(
        "viewer document built book_id=%s sections=%s segment_anchors=%s cache_version=%s",
        book_id,
        len(sections),
        total_segment_anchor_count,
        VIEWER_DOCUMENT_CACHE_VERSION,
    )

    return {
        "_cache_version": VIEWER_DOCUMENT_CACHE_VERSION,
        "_source_mtimes": source_mtimes or {},
        "project_revision": int(project_revision),
        "book": viewer_payload.get("book"),
        "chapters": chapters,
        "spine_paths": spine_paths,
        "initial_navigation": viewer_payload.get("initial_navigation"),
        "spine_boundaries": viewer_payload.get("spine_boundaries", {}),
        "document_segment_range": viewer_payload.get("document_segment_range", {}),
        "segment_uid_index": viewer_payload.get("segment_uid_index", {}),
        "segment_no_index": viewer_payload.get("segment_no_index", {}),
        "position_scheme": "spine-block-segment-v2-reader-model",
        "sections": sections,
    }


def _build_reader_document_uncached(book_id: str, *, project_revision: int) -> dict:
    paths, book, document_model, segment_items, source_html_by_path = _load_canonical_viewer_inputs(book_id)
    viewer_payload = build_viewer_payload_candidate(
        book_id=book_id,
        book=book,
        document_model=document_model,
        segment_items=segment_items,
        source_html_by_path=source_html_by_path,
    )
    return build_reader_document_candidate(
        book_id=book_id,
        viewer_payload=viewer_payload,
        segment_items=segment_items,
        source_html_by_path=source_html_by_path,
        project_revision=project_revision,
        source_mtimes=reader_document_source_mtimes(paths),
    )


def _build_reader_document_locked(book_id: str) -> dict:
    paths = get_book_paths(book_id)
    project_revision = read_project_revision(book_id)
    source_mtimes = reader_document_source_mtimes(paths)
    cached = read_reader_cache(book_id, VIEWER_DOCUMENT_CACHE_NAME)
    if cached is not None and is_reader_cache_fresh(
        cached,
        cache_version=VIEWER_DOCUMENT_CACHE_VERSION,
        source_mtimes=source_mtimes,
        project_revision=project_revision,
    ):
        require_project_revision(book_id, project_revision)
        logger.info(
            "viewer document cache hit book_id=%s cache_version=%s",
            book_id,
            VIEWER_DOCUMENT_CACHE_VERSION,
        )
        return cached
    if cached is not None:
        logger.info(
            "viewer document cache stale book_id=%s cached_version=%s expected_version=%s cached_mtimes=%s source_mtimes=%s",
            book_id,
            cached.get("_cache_version"),
            VIEWER_DOCUMENT_CACHE_VERSION,
            cached.get("_source_mtimes"),
            source_mtimes,
        )
    else:
        logger.info("viewer document cache miss book_id=%s", book_id)

    payload = _build_reader_document_uncached(book_id, project_revision=project_revision)
    require_project_revision(book_id, project_revision)
    write_reader_cache(book_id, VIEWER_DOCUMENT_CACHE_NAME, payload)
    return payload


def build_reader_document(book_id: str) -> dict:
    with acquire_project_operation(book_id, "reader_document_cache", blocking=True):
        require_current_project_snapshot(book_id)
        return _build_reader_document_locked(book_id)
