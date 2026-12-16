"""Explicit chapter export and atomic import of independent audiobook packages."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import tempfile
import zipfile
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..utils.files import copy_if_present, replace_with_retry, write_json
from . import listening_library_service as library
from .audio_probe_service import probe_audio_duration_ms
from .book_notes_service import NOTES_FILE
from .extract_service import ensure_epub_contents
from .package_reader_service import freeze_reader_chapters
from .package_export_history_service import distribution_version, read_export_history, write_export_history

logger = logging.getLogger(__name__)

PACKAGE_SCHEMA_VERSION = 3
OPUS_PROFILE = {"codec": "libopus", "bitrate": "32k", "sample_rate": 48000, "channels": 1}
# Silence closing each chapter's Opus so a chapter change is audible as a pause in every player.
# It lies past the chapter's duration_ms, which stays the sentence timeline's end.
CHAPTER_TAIL_SILENCE_MS = 700


def _relative_path(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Package path escapes its directory: {relative}")
    return path


def validate_package(root: Path) -> dict[str, Any]:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] not in (2, PACKAGE_SCHEMA_VERSION):
        raise ValueError(f"Unsupported audiobook package schema: {manifest['schema_version']}")
    if Path(manifest["book_id"]).name != manifest["book_id"] or manifest["book_id"] in {".", ".."}:
        raise ValueError("Invalid package book_id")
    if manifest["package_version"] < 1 or not manifest["chapters"]:
        raise ValueError("A package requires a version and at least one complete chapter")
    reader = json.loads((root / "reader.json").read_text(encoding="utf-8"))
    if "notes_file" in manifest and not _relative_path(root, manifest["notes_file"]).is_file():
        raise ValueError(f"Package notes missing: {manifest['notes_file']}")
    if manifest["schema_version"] == 3 and [chapter["chapter_uid"] for chapter in manifest["chapters"]] != [
        chapter["chapter_uid"] for chapter in reader["chapters"]
    ]:
        raise ValueError("Package reader chapter boundaries do not match manifest chapters")
    chapter_uids: set[str] = set()
    segment_uids: set[str] = set()
    previous_order = -1
    for chapter in manifest["chapters"]:
        if chapter["chapter_uid"] in chapter_uids or chapter["chapter_index"] <= previous_order:
            raise ValueError("Package chapters have duplicate identities or inconsistent order")
        chapter_uids.add(chapter["chapter_uid"])
        previous_order = chapter["chapter_index"]
        has_audio = "audio_file" in chapter
        if manifest["schema_version"] == 2 and not has_audio:
            raise ValueError("Schema 2 requires audio in every chapter")
        if any((key in chapter) != has_audio for key in ("subtitle_file", "duration_ms")):
            raise ValueError("Chapter audio fields must be present together")
        for key in (("audio_file", "subtitle_file") if has_audio else ()):
            path = _relative_path(root, chapter[key])
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError(f"Package media missing: {chapter[key]}")
        previous_end = 0
        if has_audio and not chapter["items"]:
            raise ValueError(f"Package chapter is empty: {chapter['chapter_uid']}")
        for item in chapter["items"]:
            uid = item["segment_uid"]
            if uid in segment_uids or uid not in reader["segment_uid_index"]:
                raise ValueError(f"Package segment identity mismatch: {uid}")
            if not has_audio and any(key in item for key in ("start_ms", "end_ms", "duration_ms")):
                raise ValueError(f"Reading-only sentence has audio timestamps: {uid}")
            if has_audio and (item["start_ms"] < previous_end or item["end_ms"] < item["start_ms"]):
                raise ValueError(f"Package timestamp order mismatch: {uid}")
            if reader["segment_uid_index"][uid]["segmentNo"] != item["segment_no"]:
                raise ValueError(f"Package reader/audio ordering mismatch: {uid}")
            location = reader["segment_uid_index"][uid]
            if location["path"] != item["path"] or location["blockIndex"] != item["block_index"]:
                raise ValueError(f"Package reader source mismatch: {uid}")
            if not 0 <= item["text_start"] < item["text_end"]:
                raise ValueError(f"Package sentence text range missing: {uid}")
            if has_audio:
                previous_end = item["end_ms"]
            segment_uids.add(uid)
        if has_audio and chapter["duration_ms"] != previous_end:
            raise ValueError(f"Package duration mismatch: {chapter['chapter_uid']}")
    return manifest


def _same_package_contents(left: Path, right: Path) -> bool:
    """Compare immutable version contents without loading chapter audio into memory."""
    left_files = {path.relative_to(left) for path in left.rglob("*") if path.is_file()}
    right_files = {path.relative_to(right) for path in right.rglob("*") if path.is_file()}
    if left_files != right_files:
        return False
    for relative in left_files:
        first, second = left / relative, right / relative
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as a, second.open("rb") as b:
            while chunk := a.read(1024 * 1024):
                if chunk != b.read(len(chunk)):
                    return False
    return True


def import_package(archive_path: Path) -> dict[str, Any]:
    library.LIBRARY_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="import-", dir=library.LIBRARY_ROOT) as temporary:
        staging = Path(temporary)
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                _relative_path(staging, member.filename)
            archive.extractall(staging)
        manifest = validate_package(staging)
        book_id, version = manifest["book_id"], manifest["package_version"]
        destination = library.LIBRARY_ROOT / book_id / "versions" / str(version)
        with library.database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous_row = connection.execute("SELECT manifest FROM packages WHERE book_id=?", (book_id,)).fetchone()
            if previous_row is not None:
                previous = json.loads(previous_row["manifest"])
                if version < previous["package_version"]:
                    raise UiError(409, "An older package cannot replace the installed version", "errors.olderPackage")
                if version == previous["package_version"]:
                    if manifest != previous or not _same_package_contents(staging, destination):
                        raise UiError(409, "The same package version has different contents", "errors.versionConflict")
                    return {"book": library.package_book_record(previous), "updated": False}
                old_chapters = {chapter["chapter_uid"] for chapter in previous["chapters"] if "audio_file" in chapter}
                new_chapters = {chapter["chapter_uid"] for chapter in manifest["chapters"] if "audio_file" in chapter}
                if not old_chapters <= new_chapters:
                    raise UiError(
                        409,
                        "The new package omits installed chapters; export a cumulative package",
                        "errors.omitted",
                    )
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                # Re-import after removing the shelf entry or recovering an
                # interrupted DB commit. Published versions are immutable.
                if validate_package(destination) != manifest or not _same_package_contents(staging, destination):
                    raise UiError(409, "A different package already uses this version", "errors.versionTaken")
            else:
                replace_with_retry(staging, destination)
            connection.execute(
                "INSERT OR REPLACE INTO packages VALUES (?, ?, ?, ?)",
                (book_id, version, json.dumps(manifest, ensure_ascii=False), library.now_iso()),
            )
            return {"book": library.package_book_record(manifest, importing=connection), "updated": previous_row is not None}


def get_package_reader(entry_id: str) -> dict[str, Any]:
    manifest, root = library.resolve_package(entry_id)
    reader = json.loads((root / "reader.json").read_text(encoding="utf-8"))
    return {**reader, "book": library.package_book_record(manifest)}


def _chapter_source_signature(items: list[dict[str, Any]], pause_settings: dict[str, int]) -> str:
    """Digest of everything that shapes a chapter's Opus; equal digests let an export reuse the old file."""
    def audio_stat(item: dict) -> list | None:
        if not item["audio_file"]:
            return None
        path = Path(item["audio_file"])
        stat = path.stat()
        return [path.name, stat.st_mtime_ns, stat.st_size]

    payload = {
        "profile": OPUS_PROFILE,
        "pauses": pause_settings,
        "chapter_tail_silence_ms": CHAPTER_TAIL_SILENCE_MS,
        "items": [[item["segment_uid"], item["start_ms"], item["end_ms"], audio_stat(item)] for item in items],
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _render_opus(path: Path, assembly_path: Path, items: list[dict[str, Any]]) -> None:
    from .audio_assembly_service import write_export_wav, run_export_ffmpeg
    write_export_wav(assembly_path, items)
    try:
        run_export_ffmpeg([
            "-y", "-i", str(assembly_path), "-map", "0:a:0", "-vn",
            "-af", f"apad=pad_dur={CHAPTER_TAIL_SILENCE_MS / 1000}",
            "-c:a", OPUS_PROFILE["codec"], "-b:a", OPUS_PROFILE["bitrate"],
            "-vbr", "on", "-application", "audio", "-compression_level", "10",
            "-ac", str(OPUS_PROFILE["channels"]), "-ar", str(OPUS_PROFILE["sample_rate"]), str(path),
        ], error_message="Package Opus encoding failed")
        if abs(probe_audio_duration_ms(path) - items[-1]["end_ms"] - CHAPTER_TAIL_SILENCE_MS) > 100:
            raise ValueError("Encoded chapter duration does not match its sentence timeline")
    finally:
        assembly_path.unlink(missing_ok=True)


def _export_base(book_id: str, history: dict, base_package_path: Path | None) -> tuple[dict | None, dict, list[str]]:
    """Resolve one comparison package; publication history also survives a moved archive."""
    path = base_package_path or (Path(history["archive"]) if history.get("archive") else None)
    if path is None:
        return None, {}, []
    if not path.is_file():
        if base_package_path is not None:
            raise UiError(404, f"비교할 패키지가 없습니다: {path}", "package.missing", path)
        return {"path": str(path), "package_version": history["version"], "available": False}, {}, [
            "직전 패키지 파일이 없어 음원을 다시 조립합니다. 파일을 옮겼다면 기존 패키지를 선택하세요.",
        ]
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest["schema_version"] not in (2, PACKAGE_SCHEMA_VERSION):
            raise UiError(409, "지원하지 않는 패키지 형식입니다.", "package.unsupported")
        if manifest["book_id"] != book_id:
            raise UiError(409, "다른 책의 패키지는 갱신 기준으로 사용할 수 없습니다.", "package.otherBook")
        sources = manifest.get("export_sources", {})
        names = set(archive.namelist())
        for source in sources.values():
            if source["audio_file"] not in names:
                raise UiError(409, f"기준 패키지의 음원이 없습니다: {source['audio_file']}", "package.noAudio", source['audio_file'])
    base = {"path": str(path), "package_version": manifest["package_version"], "available": True,
            "chapter_uids": [chapter["chapter_uid"] for chapter in manifest["chapters"] if "audio_file" in chapter]}
    warnings = [] if sources or not base["chapter_uids"] else ["기준 패키지에 음원 비교 정보가 없어 이번에는 챕터를 다시 조립합니다."]
    return base, sources, warnings


def export_pause_settings() -> dict[str, int]:
    from .app_config_service import get_app_config
    tts = get_app_config()["app_settings"]["tts"]
    return {"same_speaker_pause_ms": tts["sameSpeakerPauseMs"],
            "paragraph_break_pause_ms": tts["paragraphBreakPauseMs"],
            "speaker_change_pause_ms": tts["speakerChangePauseMs"]}


def _prepare_export(book_id: str, chapter_uids: list[str] | None, base_package_path: Path | None, *, publication: dict | None = None) -> dict:
    from .chapter_range_service import get_chapter_segment_ranges
    from .project_service import get_book_paths, load_book
    from .segment_service import get_segments, select_tts_segments
    from .reader_document_service import _build_reader_document_locked
    from .tts_rules_service import apply_prepared_tts_rules, prepare_tts_rule_application, resolve_tts_rules
    from .audio_assembly_service import build_export_manifest

    book = load_book(book_id)
    paths = get_book_paths(book_id)
    history_path = paths.metadata_dir / "package_exports.json"
    history = publication["history"] if publication is not None else read_export_history(paths)
    base, previous_sources, warnings = _export_base(book_id, history, base_package_path)
    required = set(history["chapter_uids"]) | set(base.get("chapter_uids", []) if base else [])
    reader = deepcopy(_build_reader_document_locked(book_id))
    # The reader's single visual-frontmatter group has no production/TTS identity.
    # Give that explicit chapter kind a book-local package identity, independent of its first image path.
    for chapter in reader["chapters"]:
        if chapter.get("source") == "visual_frontmatter":
            chapter["chapter_uid"] = "visual_frontmatter"
    text_segments = [item for item in get_segments(book_id) if item["content_kind"] == "text"]
    audio_ranges = {chapter["chapter_uid"]: chapter for chapter in get_chapter_segment_ranges(book_id)}
    available = []
    for chapter in reader["chapters"]:
        available.append({
            **audio_ranges.get(chapter["chapter_uid"], {"export_ready": False, "needs_regen_count": 0,
                                                       "audio_required_count": 0}),
            "chapter_uid": chapter["chapter_uid"], "chapter_index": chapter["index"],
            "chapter_title": chapter["title"], "chapter_href": chapter["href"],
        })
    selected = chapter_uids if chapter_uids is not None else [
        chapter["chapter_uid"] for chapter in available if chapter["export_ready"] and not chapter["needs_regen_count"]
    ]
    requested = set(selected) | required
    missing = requested - {chapter["chapter_uid"] for chapter in available}
    if missing:
        raise HTTPException(status_code=409, detail={
            "ui": {"code": "package.chapterMissing"},
            "message": "이전에 내보낸 챕터가 현재 프로젝트에 없습니다. 챕터 구조를 확인하세요.",
            "chapter_uids": sorted(missing),
        })
    version = publication["version"] if publication is not None else max(
        history["version"], base["package_version"] if base else 0, distribution_version(book_id)) + 1
    preserved_audio = {}
    if publication is not None:
        from .package_preserved_audio_service import plan_preserved_audio
        blocked = [chapter["chapter_uid"] for chapter in available if chapter["chapter_uid"] in required
                   and (not chapter["export_ready"] or chapter["needs_regen_count"])]
        preserved_audio = plan_preserved_audio(text_segments, blocked, publication["archives"])
    pause_settings = publication["pauses"] if publication is not None else export_pause_settings()
    prepared_rules = prepare_tts_rule_application(*resolve_tts_rules(book_id)) if requested - set(preserved_audio or {}) else None
    tts_segments = None  # composed once for every included chapter
    chapters = []
    prepared = {}
    counts = dict.fromkeys(("reuse", "rebuild", "new", "blocked"), 0)
    for chapter in available:
        uid = chapter["chapter_uid"]
        included = uid in requested
        action, reason_code, reason = "text", "package.text", "본문 포함 · 오디오 없음"
        if included:
            if preserved_audio and uid in preserved_audio:
                action, reason_code, reason = "reuse", "package.keep", "이 PC에 WAV가 없어 직전 패키지의 음원·시간표를 보존합니다."
                prepared[uid] = {"preserved": preserved_audio[uid]}
            elif not chapter["export_ready"] or chapter["needs_regen_count"]:
                action, reason_code, reason = "blocked", "package.blocked", "라벨링 또는 음성 생성이 필요합니다."
            else:
                if tts_segments is None:
                    from .timeline_service import get_timeline_uid_index
                    tts_segments = select_tts_segments(book_id)
                    snapshots = get_timeline_uid_index(book_id)
                    for segment in tts_segments:
                        segment["synthesis_group"] = snapshots.get(segment["segment_uid"], {}).get("synthesis_group")
                selected_items = [apply_prepared_tts_rules(item, prepared_rules=prepared_rules) for item in tts_segments
                                  if chapter["start_segment_no"] <= item["segment_no"] <= chapter["end_segment_no"]]
                timeline = build_export_manifest(project_segments_dir=paths.audio_segments_dir, items=selected_items, **pause_settings)
                signature = _chapter_source_signature(timeline["items"], pause_settings)
                previous = previous_sources.get(uid)
                if previous and previous["signature"] == signature:
                    action, reason_code, reason = "reuse", "package.reuse", "변경 없는 챕터 음원을 재사용합니다."
                elif uid in required:
                    action, reason_code, reason = "rebuild", "package.rebuild", "변경된 음원·순서·간격 또는 없는 비교 정보로 다시 조립합니다."
                else:
                    action, reason_code, reason = "new", "package.new", "추가할 챕터의 음원을 조립합니다."
                prepared[uid] = {"selected": selected_items, "timeline": timeline, "signature": signature,
                                 "previous_source": previous}
            counts[action] += 1
        chapters.append({**chapter, "included": included, "previously_exported": uid in required,
                         "action": action, "reason": reason, "reason_code": reason_code})
    plan = {"book_id": book_id, "package_version": version, "base_package": base, "chapters": chapters,
            "counts": counts, "can_export": bool(available) and not counts["blocked"], "warnings": warnings,
            "warning_codes": ["package.noFile" if not base["available"] else "package.noComparison"] if warnings else []}
    return {"plan": plan, "prepared": prepared, "book": book, "paths": paths, "history_path": history_path,
            "reader": reader, "text_segments": text_segments, "preserved_audio": preserved_audio}


def preview_export(book_id: str, chapter_uids: list[str] | None = None, base_package_path: Path | None = None) -> dict:
    from .project_state_service import acquire_project_operation
    with acquire_project_operation(book_id, "package_preview", blocking=True):
        return _prepare_export(book_id, chapter_uids, base_package_path)["plan"]


def export_package(book_id: str, chapter_uids: list[str], output_dir: Path, base_package_path: Path | None = None, *, mobile_images: bool = False) -> dict[str, Any]:
    from .project_state_service import acquire_project_operation
    from .readio_library_service import LIBRARY_ROOT
    if output_dir.resolve().is_relative_to(LIBRARY_ROOT.resolve()):
        raise UiError(409, "Readio 발행 전용 폴더입니다. 다른 내보내기 폴더를 선택하세요.", "package.dedicated")
    with acquire_project_operation(book_id, "package_export", blocking=True):
        return _export_package_locked(book_id, chapter_uids, output_dir, base_package_path, mobile_images=mobile_images)


def versioned_packages(directory: Path):
    for path in directory.glob("*.abk"):
        match = re.fullmatch(r"(.+)-v([1-9][0-9]*)\.abk", path.name)
        if match:
            yield match[1], int(match[2]), path


def remove_superseded(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # A locked old file must not turn a committed export into a failure.
        logger.warning("Could not remove superseded package %s", path, exc_info=True)


def _export_package_locked(book_id: str, chapter_uids: list[str] | None, output_dir: Path, base_package_path: Path | None, *, mobile_images: bool = False, publication: dict | None = None) -> dict[str, Any]:
    from .character_cast_service import get_character_cast_index
    preparation = _prepare_export(book_id, chapter_uids, base_package_path, publication=publication)
    plan = preparation["plan"]
    if not plan["can_export"]:
        raise HTTPException(status_code=409, detail={"ui": {"code": "package.chooseCompleted"}, "message": "완성된 챕터를 선택하세요. 기존 챕터에 변경이 있으면 음성을 먼저 생성해야 합니다.", "plan": plan})
    paths, book = preparation["paths"], preparation["book"]
    character_cast = get_character_cast_index(book_id) if any("preserved" not in value for value in preparation["prepared"].values()) else {}
    chapters = plan["chapters"]
    version = plan["package_version"]
    paths.runtime_cache_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{book_id}-v{version}.abk"
    if target.exists():
        if publication is not None:
            with zipfile.ZipFile(target) as archive:
                existing = json.loads(archive.read("manifest.json"))
            if existing.get("publication_source_signature") == publication["source_signature"]:
                # Retry a failed catalog/cover commit without deleting/recreating a Drive filename.
                return {"path": str(target), "book_id": book_id, "package_version": version,
                        "chapter_count": len(existing["chapters"]),
                        "audio_chapter_count": sum("audio_file" in c for c in existing["chapters"]),
                        "duration_ms": sum(c.get("duration_ms", 0) for c in existing["chapters"]),
                        "reused_chapter_count": 0, "rendered_chapter_count": 0,
                        "preserved_audio_chapter_count": len(preparation["preserved_audio"])}
        raise UiError(
            409,
            f"Export already exists: {target}. Select it as the base package to export the next version.",
            "errors.exportExists",
            target,
        )
    sources = {}
    export_chapters = []
    reuses_base = any(chapter["action"] == "reuse" and "preserved" not in preparation["prepared"][chapter["chapter_uid"]] for chapter in chapters)
    previous_archive = zipfile.ZipFile(plan["base_package"]["path"]) if reuses_base else nullcontext()
    with previous_archive as base_archive, tempfile.TemporaryDirectory(prefix="package-export-", dir=paths.runtime_cache_dir) as temporary:
        staging = Path(temporary)
        (staging / "audio").mkdir()
        for chapter in chapters:
            uid = chapter["chapter_uid"]
            if not chapter["included"]:
                # Reading keeps every text kind, including skip_tts separators, without requiring labels.
                portable_items = [{key: item[key] for key in (
                    "segment_uid", "segment_no", "text", "path", "block_index", "text_start", "text_end",
                    "sentence_index", "text_kind", "skip_tts",
                )} for item in preparation["text_segments"] if item["chapter_uid"] == uid]
                export_chapters.append({key: chapter[key] for key in (
                    "chapter_uid", "chapter_index", "chapter_title", "chapter_href",
                )} | {"items": portable_items})
                continue
            prepared = preparation["prepared"][uid]
            if "preserved" in prepared:
                preserved = prepared["preserved"]
                old = preserved["chapter"]
                stem = f"chapter-{len(export_chapters) + 1:04d}"
                audio_file, subtitle_file = f"audio/{stem}.opus", f"audio/{stem}.srt"
                with zipfile.ZipFile(preserved["archive"]) as old_archive:
                    for old_file, new_file in ((old["audio_file"], audio_file), (old["subtitle_file"], subtitle_file)):
                        with old_archive.open(old_file) as source, (staging / new_file).open("wb") as destination:
                            shutil.copyfileobj(source, destination)
                current = {item["segment_uid"]: item for item in preparation["text_segments"]}
                portable_items = [{**item, **{key: current[item["segment_uid"]][key] for key in (
                    "segment_no", "path", "block_index", "text_start", "text_end", "sentence_index",
                )}} for item in old["items"]]
                export_chapters.append({**old, "chapter_index": chapter["chapter_index"],
                    "chapter_title": chapter["chapter_title"], "chapter_href": chapter["chapter_href"],
                    "audio_file": audio_file, "subtitle_file": subtitle_file, "items": portable_items})
                old_source = preserved["source"]
                if old_source:
                    sources[uid] = {**old_source, "audio_file": audio_file}
                continue
            selected, timeline = prepared["selected"], prepared["timeline"]
            items = timeline["items"]
            # Chapter IDs are opaque; filenames use the immutable chapter order
            # within this package, not OS-sensitive chapter titles.
            stem = f"chapter-{len(export_chapters) + 1:04d}"
            audio_file, subtitle_file = f"audio/{stem}.opus", f"audio/{stem}.srt"
            if chapter["action"] == "reuse":
                with base_archive.open(prepared["previous_source"]["audio_file"]) as source, (staging / audio_file).open("wb") as destination:
                    shutil.copyfileobj(source, destination)
            else:
                _render_opus(staging / audio_file, staging / "assembly.wav", items)
            (staging / subtitle_file).write_text(timeline["srt_text"], encoding="utf-8-sig")
            portable_items = [{key: item[key] for key in (
                "segment_uid", "segment_no", "speaker", "text", "tts_text", "start_ms", "end_ms", "duration_ms", "skip_tts",
            )} for item in items]
            source_by_uid = {item["segment_uid"]: item for item in selected}
            for item in portable_items:
                source = source_by_uid[item["segment_uid"]]
                item["speaker_name"] = character_cast.get(item["speaker"], {}).get("name") or item["speaker"]
                item.update({key: source[key] for key in ("path", "block_index", "text_start", "text_end", "sentence_index", "text_kind")})
            export_chapters.append({
                "chapter_uid": uid, "chapter_index": chapter["chapter_index"],
                "chapter_title": chapter["chapter_title"], "chapter_href": chapter["chapter_href"],
                "duration_ms": items[-1]["end_ms"], "audio_file": audio_file,
                "subtitle_file": subtitle_file, "items": portable_items,
            })
            sources[uid] = {"signature": prepared["signature"], "audio_file": audio_file}
        frozen_book = {key: book[key] for key in ("title", "metadata", "library") if key in book}
        frozen_book["id"] = book_id
        reader = freeze_reader_chapters(preparation["reader"], export_chapters)
        reader["book"] = frozen_book
        # Preserve EPUB media/CSS for the shared reader. No source EPUB, labels,
        # generation settings, project paths, or WAVs are package dependencies.
        asset_root = staging / "assets"
        shutil.copytree(ensure_epub_contents(paths), asset_root,
                        ignore=shutil.ignore_patterns("*.html", "*.xhtml", "*.htm", "*.opf", "*.ncx", "*.xml", "mimetype"))
        cover = paths.cover_image
        cover_file = None
        if cover is not None:
            cover_file = (Path("assets") / cover.relative_to(paths.epub_contents_dir)).as_posix()
            if not (staging / cover_file).is_file():
                raise FileNotFoundError(f"Package cover asset missing: {cover_file}")
        manifest = {
            "schema_version": PACKAGE_SCHEMA_VERSION, "book_id": book_id,
            "package_version": version, "created_at": library.now_iso(),
            "book": frozen_book, "cover_file": cover_file, "chapters": export_chapters,
            "export_sources": sources,
        }
        if copy_if_present(paths.project_dir / NOTES_FILE, staging / NOTES_FILE):
            manifest["notes_file"] = reader["notes_file"] = NOTES_FILE
        if publication is not None:
            manifest["publication_source_signature"] = publication["source_signature"]
        if mobile_images:
            from .readio_image_service import recompress_images
            recompress_images(staging, reader, manifest)
        write_json(staging / "reader.json", reader)
        write_json(staging / "manifest.json", manifest)
        validate_package(staging)
        # Build on the target's volume so publication is one atomic rename. Prefer the local
        # cache there, so a Drive-synced output folder never sees the partial archive.
        archive_dir = paths.runtime_cache_dir if paths.runtime_cache_dir.anchor.lower() == output_dir.resolve().anchor.lower() else output_dir
        with tempfile.NamedTemporaryFile(prefix=".audiobook-", suffix=".tmp", dir=archive_dir, delete=False) as temporary_archive:
            archive_temp = Path(temporary_archive.name)
        try:
            with zipfile.ZipFile(archive_temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for file in sorted(staging.rglob("*")):
                    if file.is_file():
                        archive.write(file, file.relative_to(staging).as_posix())
            replace_with_retry(archive_temp, target)
        finally:
            archive_temp.unlink(missing_ok=True)
    if publication is None:
        try:
            write_export_history(paths, {"version": version, "chapter_uids": [chapter["chapter_uid"] for chapter in chapters if chapter["included"]]},
                                 str(target))
        except OSError:
            # Only this attempt's new file is uncommitted. Keep the previous package and ledger.
            target.unlink()
            raise
        for previous_id, previous_version, path in versioned_packages(output_dir):
            if previous_id == book_id and previous_version < version:
                remove_superseded(path)
    return {"path": str(target), "book_id": book_id, "package_version": version,
            "chapter_count": len(chapters), "audio_chapter_count": sum("audio_file" in chapter for chapter in export_chapters),
            "duration_ms": sum(chapter.get("duration_ms", 0) for chapter in export_chapters),
            "reused_chapter_count": plan["counts"]["reuse"],
            "rendered_chapter_count": plan["counts"]["new"] + plan["counts"]["rebuild"],
            "preserved_audio_chapter_count": len(preparation["preserved_audio"])}
