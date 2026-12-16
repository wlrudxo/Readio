"""One source resolver for the shared project/package viewer."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException

from ..ui_error import UiError
from . import listening_library_service as library
from .audiobook_package_service import get_package_reader


def get_book(entry_id: str) -> dict[str, Any]:
    if library.is_package_entry(entry_id):
        return library.package_book_record(library.get_package_manifest(entry_id))
    from .project_service import load_book
    return {**load_book(entry_id), "book_id": entry_id, "source_kind": "project", "can_produce": True}


def get_reader(entry_id: str) -> dict[str, Any]:
    if library.is_package_entry(entry_id):
        return get_package_reader(entry_id)
    from .reader_document_service import build_reader_document
    reader = build_reader_document(entry_id)
    return {**reader, "book": {**reader["book"], "book_id": entry_id, "source_kind": "project", "can_produce": True}}


def get_package_segments(entry_id: str) -> list[dict[str, Any]]:
    manifest = library.get_package_manifest(entry_id)
    result = []
    for chapter in manifest["chapters"]:
        has_audio = "audio_file" in chapter
        for item in chapter["items"]:
            result.append({
                **item, "chapter_uid": chapter["chapter_uid"], "chapter_index": chapter["chapter_index"],
                "chapter_title": chapter["chapter_title"], "chapter_href": chapter["chapter_href"],
                "content_kind": "text",
                "has_segment_audio": has_audio and not item["skip_tts"], "playable": has_audio and not item["skip_tts"],
                "has_audio": has_audio and not item["skip_tts"], "generated": has_audio,
                "audio_url": audio_url(entry_id, chapter["chapter_uid"], manifest["package_version"]) if has_audio else None,
            })
    return result


def audio_url(entry_id: str, media_uid: str, version: int | None = None) -> str:
    return f"/books/{quote(entry_id, safe='')}/audio?media_uid={quote(media_uid, safe='')}" + (f"&version={version}" if version else "")


def get_playback(entry_id: str) -> dict[str, Any]:
    if library.is_package_entry(entry_id):
        manifest = library.get_package_manifest(entry_id)
        media = [{
            "media_uid": chapter["chapter_uid"], "chapter_uid": chapter["chapter_uid"],
            "chapter_index": chapter["chapter_index"], "chapter_title": chapter["chapter_title"],
            "chapter_start_ms": 0, "duration_ms": chapter["duration_ms"], "lead_in_ms": 0,
            "revision": str(manifest["package_version"]), "audio_url": audio_url(entry_id, chapter["chapter_uid"], manifest["package_version"]),
            "items": chapter["items"],
        } for chapter in manifest["chapters"] if "audio_file" in chapter]
        return {"book_id": entry_id, "source_kind": "package", "media": media}
    from .app_config_service import get_app_config
    from .segment_service import get_segments_view
    from .tts_audio_service import annotate_inter_segment_pauses
    tts = get_app_config()["app_settings"]["tts"]
    items = get_segments_view(entry_id)
    by_chapter: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_chapter.setdefault(item["chapter_uid"], []).append(item)
    media = []
    for chapter_uid, chapter_items in by_chapter.items():
        annotated = annotate_inter_segment_pauses(chapter_items, same_speaker_pause_ms=tts["sameSpeakerPauseMs"],
                                                 paragraph_break_pause_ms=tts["paragraphBreakPauseMs"],
                                                 speaker_change_pause_ms=tts["speakerChangePauseMs"])
        cursor_ms = 0
        pending_pause_ms = 0
        for item in annotated:
            if item["skip_tts"]:
                pending_pause_ms += int(item.get("pause_ms") or 0)
                continue
            if not item["has_segment_audio"]:
                pending_pause_ms = 0
                continue
            path = Path(item["audio_segment_path"])
            stat = path.stat()
            duration_ms = int(item["duration_ms"])
            lead_in_ms = int(item["lead_in_ms"]) + pending_pause_ms
            cursor_ms += lead_in_ms
            media.append({
                "media_uid": item["segment_uid"], "chapter_uid": chapter_uid,
                "chapter_index": item["chapter_index"], "chapter_title": item["chapter_title"],
                "chapter_start_ms": cursor_ms, "duration_ms": duration_ms, "lead_in_ms": lead_in_ms,
                "revision": f"{stat.st_mtime_ns}:{stat.st_size}", "audio_url": audio_url(entry_id, item["segment_uid"]),
                "items": [{"segment_uid": item["segment_uid"], "segment_no": item["segment_no"],
                           "start_ms": 0, "end_ms": duration_ms, "duration_ms": duration_ms, "skip_tts": False}],
            })
            cursor_ms += duration_ms
            pending_pause_ms = 0
    return {"book_id": entry_id, "source_kind": "project", "media": media}


def get_audio_path(entry_id: str, media_uid: str, version: int | None = None) -> Path:
    if library.is_package_entry(entry_id):
        manifest, root = library.resolve_package(entry_id, version)
        chapter = next((chapter for chapter in manifest["chapters"] if chapter["chapter_uid"] == media_uid), None)
        if chapter is None or "audio_file" not in chapter:
            raise UiError(404, f"Package chapter not found: {media_uid}", "errors.packageChapter", media_uid)
        return root / chapter["audio_file"]
    from .project_service import get_book_paths
    from .project_snapshot_service import require_current_project_snapshot
    from .segment_status_service import resolve_segment_audio_state
    from .timeline_service import get_timeline_uid_index

    segments = require_current_project_snapshot(entry_id)["segments"]
    if any(item["segment_uid"] == media_uid for item in segments):
        _, path = resolve_segment_audio_state(
            get_book_paths(entry_id).audio_segments_dir, segment_uid=media_uid, speaker_key=None,
            timeline_item=get_timeline_uid_index(entry_id).get(media_uid, {}),
        )
        if path:
            return Path(path)
    raise UiError(404, f"Segment audio not found: {media_uid}", "errors.segmentAudio", media_uid)


def get_asset_path(entry_id: str, asset_path: str) -> Path:
    if library.is_package_entry(entry_id):
        root = library.get_package_directory(entry_id) / "assets"
    else:
        from .extract_service import ensure_epub_contents
        from .project_service import get_book_paths
        root = ensure_epub_contents(get_book_paths(entry_id))
    target = (root / asset_path).resolve()
    if not target.is_relative_to(root.resolve()):
        raise HTTPException(status_code=400, detail="Reader asset path escapes the content directory")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Reader asset not found: {asset_path}")
    return target


def get_cover_path(entry_id: str) -> Path:
    if library.is_package_entry(entry_id):
        manifest, root = library.resolve_package(entry_id)
        if not manifest["cover_file"]:
            raise HTTPException(status_code=404, detail="Package cover is missing")
        return root / manifest["cover_file"]
    from .cover_service import find_cover_path
    return find_cover_path(entry_id)
