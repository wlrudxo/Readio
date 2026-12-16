"""Publish the latest cumulative package and a small Drive-readable catalog."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import threading
import zipfile
from pathlib import Path

from fastapi import HTTPException

from ..ui_error import error_message
from PIL import Image, ImageOps

from ..config import DATA_DIR, PROJECTS_DIR, GLOBAL_TTS_RULES_PATH
from ..utils.files import read_json, write_json, replace_with_retry
from ..utils.jsonl import read_jsonl
from . import audiobook_package_service as packages
from .book_notes_service import NOTES_FILE
from .listening_library_service import now_iso
from .package_export_history_service import read_export_history
from .project_service import get_book_paths
from .project_state_service import acquire_project_operation
from .readio_image_service import IMAGE_POLICY_VERSION
from .package_preserved_audio_service import plan_preserved_audio

logger = logging.getLogger(__name__)
LIBRARY_ROOT = DATA_DIR / "readio_library"
_publish_lock = threading.Lock()


def _catalog() -> dict:
    catalog = read_json(LIBRARY_ROOT / "catalog.json", default={"schema_version": 1, "books": []})
    if catalog["schema_version"] != 1:
        raise ValueError(f"Unsupported Readio catalog schema: {catalog['schema_version']}")
    return catalog


def _stat(path: Path) -> list[int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [stat.st_mtime_ns, stat.st_size]


def _completed_package(book_id: str, history: dict, candidates: list[Path]) -> Path | None:
    if history.get("archive") and Path(history["archive"]).is_file():
        path = Path(history["archive"])
        if path.resolve().is_relative_to(LIBRARY_ROOT.resolve()):
            raise ValueError(f"Completion history points to a Readio distribution: {book_id}")
        return path
    versions = []
    for path in candidates:
        if not path.is_file():
            continue
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        if manifest["book_id"] != book_id or manifest["schema_version"] not in (2, 3):
            raise ValueError(f"Invalid previous package for {book_id}: {path}")
        versions.append((manifest["package_version"], str(path), path))
    return max(versions)[2] if versions else None


def _publication_inputs(entry: dict | None, history: dict, completed: Path | None) -> dict:
    archives = []
    if entry:
        previous = LIBRARY_ROOT / entry["package_file"]
        if previous.is_file():
            archives.append(previous)
        elif entry["audio_chapter_count"]:
            raise FileNotFoundError(f"Previous audio distribution is missing: {previous}")
    if completed:
        archives.append(completed)
    complete_version = history["version"]
    chapters = set(history["chapter_uids"])
    for path in archives:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        if path == completed:
            complete_version = max(complete_version, manifest["package_version"])
        chapters.update(chapter["chapter_uid"] for chapter in manifest["chapters"] if "audio_file" in chapter)
    return {"history": {"version": complete_version, "chapter_uids": sorted(chapters)},
            "archives": archives,
            "version": max(entry["package_version"] if entry else 0, complete_version) + 1}


def _batch_inputs() -> dict:
    from .reference_voice_service import list_voice_library_items
    candidates = {}
    for book_id, _, path in packages.versioned_packages(DATA_DIR):
        candidates.setdefault(book_id, []).append(path)
    return {"candidates": candidates, "pauses": packages.export_pause_settings(), "rules": _stat(GLOBAL_TTS_RULES_PATH),
            "voices": {item["ref_audio"]: item["asset_fingerprint"] for item in list_voice_library_items() if item["ready"]}}


def source_signature(book_id: str) -> str:
    return _book_inputs(book_id, _batch_inputs())[0]


def _book_inputs(book_id: str, batch: dict) -> tuple[str, dict, Path | None]:
    paths = get_book_paths(book_id)
    history = read_export_history(paths)
    base = _completed_package(book_id, history, batch["candidates"].get(book_id, []))
    inputs = [paths.book_json, paths.project_state_json, paths.timeline_json,
              *(paths.project_dir / name for name in ("ruby_tts.json", "gaiji_text.json", "ruby_kana_size.json"))]
    for directory in (paths.source_dir, paths.segments_dir, paths.metadata_dir):
        inputs.extend(path for path in directory.rglob("*") if path.is_file() and path.name != "package_exports.json")
    source = [[str(path.relative_to(paths.project_dir)), _stat(path)] for path in sorted(inputs)]
    audio = []
    if paths.audio_segments_dir.exists():
        # Newly ready chapters must trigger publication even before a completed export exists.
        audio = [[path.name, _stat(path)] for path in sorted(paths.audio_segments_dir.glob("*.wav"))]
    assembly = None
    if audio:
        cast = read_json(paths.character_cast_json, default={})
        refs = {item["ref_audio"] for item in cast.get("items", []) if item.get("ref_audio")}
        assembly = {"pauses": batch["pauses"], "rules": batch["rules"],
                    "voices": {ref: batch["voices"].get(ref) for ref in refs},
                    "profile": packages.OPUS_PROFILE, "tail_ms": packages.CHAPTER_TAIL_SILENCE_MS}
    payload = {"image_policy": IMAGE_POLICY_VERSION, "schema": packages.PACKAGE_SCHEMA_VERSION,
               "reader_version": _reader_version(), "source": source, "audio": audio,
               "history": {"version": history["version"], "chapter_uids": history["chapter_uids"]},
               "previous_package": _stat(base) if base else None,
               "publication_policy": "ready-audio-union-preserved-v2-independent-history",
               "assembly": assembly}
    notes = _stat(paths.project_dir / NOTES_FILE)
    if notes is not None:
        payload["notes"] = notes
    signature = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return signature, history, base


def _reader_version() -> int:
    from .reader_document_service import VIEWER_DOCUMENT_CACHE_VERSION
    return VIEWER_DOCUMENT_CACHE_VERSION


def _unchanged(entry: dict | None, signature: str) -> bool:
    return bool(entry and entry["source_signature"] == signature
                and (LIBRARY_ROOT / entry["package_file"]).is_file()
                and (not entry["cover_file"] or (LIBRARY_ROOT / entry["cover_file"]).is_file()))


def _thumbnail(archive: zipfile.ZipFile, cover: str | None) -> bytes | None:
    if cover is None:
        return None
    with Image.open(io.BytesIO(archive.read(cover))) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        image.thumbnail((480, 480), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, "JPEG", quality=82, optimize=True)
        return output.getvalue()


def _publish_book(book_id: str, entries: dict[str, dict], batch: dict, *, dry_run: bool) -> dict:
    # The signature and exporter see one project revision; catalog writes are serialized globally.
    with acquire_project_operation(book_id, "readio_publish", blocking=True):
        signature, history, completed = _book_inputs(book_id, batch)
        previous = entries.get(book_id)
        unchanged = _unchanged(previous, signature)
        if unchanged and not dry_run:
            return {"book_id": book_id, "status": "skipped"}
        publication = _publication_inputs(previous, history, completed)
        if dry_run:
            return {"book_id": book_id, "status": "skipped" if unchanged else "planned",
                    **_check_sources(book_id, publication)}
        paths = get_book_paths(book_id)
        publication.update(source_signature=signature, pauses=batch["pauses"])
        base = publication["archives"][0] if publication["archives"] else None
        result = packages._export_package_locked(book_id, None, LIBRARY_ROOT, base,
                         mobile_images=True, publication=publication)
        target = Path(result["path"])
        with zipfile.ZipFile(target) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            thumbnail = _thumbnail(archive, manifest["cover_file"])
        cover_file = f"covers/{book_id}.jpg" if thumbnail is not None else None
        if thumbnail is not None:
            destination = LIBRARY_ROOT / cover_file
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Stage in the local cache on the same volume; Drive only sees the finished file.
            staging = paths.runtime_cache_dir / "readio-cover.jpg.tmp"
            staging.write_bytes(thumbnail)
            replace_with_retry(staging, destination)
        book = manifest["book"]
        entry = {"book_id": book_id, "title": book["title"], "author": book.get("metadata", {}).get("author"),
                 "package_version": manifest["package_version"], "package_file": target.name,
                 "package_bytes": target.stat().st_size, "cover_file": cover_file,
                 "chapter_count": len(manifest["chapters"]),
                 "audio_chapter_count": sum("audio_file" in chapter for chapter in manifest["chapters"]),
                 "character_count": sum(len(item["text"]) for chapter in manifest["chapters"] for item in chapter["items"]),
                 "source_signature": signature}
        candidate = {**entries, book_id: entry}
        catalog_staging = paths.runtime_cache_dir / "readio_publish" / "catalog.json"
        write_json(catalog_staging, {"schema_version": 1, "updated_at": now_iso(),
                                    "books": sorted(candidate.values(), key=lambda book: book["book_id"])})
        replace_with_retry(catalog_staging, LIBRARY_ROOT / "catalog.json")
        entries[book_id] = entry
        # The catalog now references the new file. Failed publication keeps the old package available.
        if previous:
            packages.remove_superseded(LIBRARY_ROOT / previous["package_file"])
        return {"book_id": book_id, "status": "published", **result}


def _check_sources(book_id: str, publication: dict) -> dict:
    """Read-only preflight: use canonical stamp/resolver without extraction, caches, or encoding."""
    from .epub_chapter_service import CHAPTER_SCHEMA_VERSION
    from .segmentation_ruleset_service import describe_segment_manifest_status, load_segmentation_settings
    from .segment_v2_service import hydrate_segments
    from .segment_service import flatten_v2_segment_items
    from .ruby_annotation_service import RUBY_SCHEMA_VERSION, project_segment_ruby
    from .reader_document_service import build_viewer_payload_candidate
    from .project_snapshot_service import document_v2_transaction_dirs

    paths = get_book_paths(book_id)
    if document_v2_transaction_dirs(paths):
        raise ValueError("incomplete_rebuild_transaction")
    book = read_json(paths.book_json)
    model = read_json(paths.document_model_json)
    segments = read_jsonl(paths.segments_jsonl)
    if model is None or not segments:
        raise ValueError("segments_missing")
    status = describe_segment_manifest_status(read_json(paths.segment_manifest_json), document_model=model,
        segment_overrides=read_json(paths.segment_overrides_json, default={"schema_version": 1, "splits": []}),
        segmentation_settings=load_segmentation_settings(book_id))
    if status["status"] != "current":
        raise ValueError(", ".join(status["mismatches"]))
    if model["chapter_schema_version"] != CHAPTER_SCHEMA_VERSION:
        raise ValueError("chapter_schema_version: rebuild document-v2")
    if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
        raise ValueError("ruby annotations missing: preview and save ruby settings")
    items = flatten_v2_segment_items(project_segment_ruby(hydrate_segments(segments, model), model))
    with zipfile.ZipFile(paths.epub) as epub:
        sources = {spine["path"]: epub.read(spine["path"]).decode("utf-8") for spine in model["spine"] if spine["include_in_reader"]}
        build_viewer_payload_candidate(book_id=book_id, book=book, document_model=model,
                                       segment_items=items, source_html_by_path=sources)
        cover = read_json(paths.source_dir / "cover.json", default={}).get("path")
        if cover:
            with Image.open(io.BytesIO(epub.read(cover))) as image:
                image.verify()
    from .chapter_range_service import get_chapter_segment_ranges
    ranges = get_chapter_segment_ranges(book_id)
    ready = {chapter["chapter_uid"] for chapter in ranges if chapter["export_ready"] and not chapter["needs_regen_count"]}
    required = publication["history"]["chapter_uids"]
    preserved = plan_preserved_audio(items, [uid for uid in required if uid not in ready], publication["archives"])
    return {"preserved_audio_chapter_count": len(preserved), "ready_audio_chapter_count": len(ready)}


def publish_library(book_ids: list[str] | None = None, *, dry_run: bool = False):
    """Yield NDJSON-ready events. Failures are reported per book, never hidden or fatal to the batch."""
    with _publish_lock:
        entries = {entry["book_id"]: entry for entry in _catalog()["books"]}
        batch = _batch_inputs()
        selected = list(dict.fromkeys(book_ids)) if book_ids is not None else [
            path.parent.name for path in sorted(PROJECTS_DIR.glob("*/book.json"))]
        counts = {"published": 0, "planned": 0, "skipped": 0, "failed": 0, "preserved_audio_chapters": 0}
        results = []
        yield {"type": "started", "total": len(selected)}
        for index, book_id in enumerate(selected):
            try:
                result = _publish_book(book_id, entries, batch, dry_run=dry_run)
            except Exception as exc:
                # Batch boundary: retain the exact error and traceback, and continue with other books.
                logger.exception("Readio publication failed: %s", book_id)
                result = {"book_id": book_id, "status": "failed", "error": str(exc.detail) if isinstance(exc, HTTPException) else str(exc)}
                if isinstance(exc, HTTPException):
                    result.update(error_message(exc))
            counts[result["status"]] += 1
            counts["preserved_audio_chapters"] += result.get("preserved_audio_chapter_count", 0)
            results.append(result)
            message = f"{index + 1}/{len(selected)}권 · 발행 {counts['published']} · 건너뜀 {counts['skipped']} · 실패 {counts['failed']}"
            yield {
                "type": "progress", "completed": index + 1, "total": len(selected),
                "counts": dict(counts), "book": result, "message": message,
                "ui": {"code": "publish.progress", "params": [
                    index + 1, len(selected), counts["published"], counts["skipped"], counts["failed"],
                ]},
            }
        yield {"type": "complete", "result": {"dry_run": dry_run, "counts": counts, "books": results}}
