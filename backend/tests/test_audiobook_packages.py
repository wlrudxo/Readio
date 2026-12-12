from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import audiobook_package_service as packages
from app.services import listening_library_service as library
from app.services import app_config_service, chapter_range_service, character_cast_service, project_service, reader_document_service, segment_service, tts_rules_service
from app.services.segment_identity_service import build_segment_audio_filename
from app.services.reader_navigation_service import build_navigation_target


@pytest.fixture
def library_home(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "LIBRARY_ROOT", tmp_path / "library")
    monkeypatch.setattr(library, "DATABASE_PATH", tmp_path / "state.sqlite3")
    monkeypatch.setattr(packages, "distribution_version", lambda _: 0)
    return tmp_path


@pytest.fixture
def project(library_home, monkeypatch):
    root = library_home / "project"
    paths = SimpleNamespace(project_dir=root, workspace_dir=root / "local", metadata_dir=root / "metadata", source_dir=root / "source", audio_segments_dir=root / "wav",
                            runtime_cache_dir=root / "cache", epub_contents_dir=root / "source" / "epub_contents")
    for directory in vars(paths).values():
        directory.mkdir(parents=True, exist_ok=True)
    paths.cover_image = None
    monkeypatch.setattr(packages, "ensure_epub_contents", lambda paths: paths.epub_contents_dir)
    items = []
    index = {}
    sections = []
    chapters = []
    for number in range(1, 5):
        chapter_index = (number - 1) // 2
        uid, path = f"seg_{number:012x}", f"chapter-{chapter_index}.xhtml"
        item = {"segment_no": number, "segment_uid": uid, "chapter_uid": f"chapter-{chapter_index}",
                "chapter_index": chapter_index, "speaker": "narrator", "text": f"문장 {number}",
                "tts_text": f"문장 {number}", "content_kind": "text", "skip_tts": False, "path": path, "block_index": number,
                "text_start": 0, "text_end": 4, "sentence_index": 0, "text_kind": "body"}
        items.append(item)
        index[uid] = {"segmentNo": number, "path": path, "blockIndex": number}
        with wave.open(str(paths.audio_segments_dir / build_segment_audio_filename(uid, "narrator")), "wb") as audio:
            audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            audio.writeframes(struct.pack("<h", 1000) * 4800)
    for chapter_index in range(2):
        chapter_items = [item for item in items if item["chapter_index"] == chapter_index]
        path = chapter_items[0]["path"]
        chapters.append({"chapter_uid": f"chapter-{chapter_index}", "chapter_index": chapter_index,
                         "chapter_title": f"챕터 {chapter_index}", "chapter_href": path,
                         "start_segment_no": chapter_items[0]["segment_no"], "end_segment_no": chapter_items[-1]["segment_no"],
                         "export_ready": True, "needs_regen_count": 0})
        sections.append({"path": path, "spine_index": chapter_index, "title": f"챕터 {chapter_index}",
                         "chapter_path": path, "chapter_title": f"챕터 {chapter_index}", "asset_base_path": "",
                         "html": "".join(f'<p data-reader-block-index="{item["block_index"]}" data-reader-segment-no="{item["segment_no"]}" data-reader-segment-uid="{item["segment_uid"]}">{item["text"]}</p>' for item in chapter_items),
                         "text_preview": "", "char_count": 8})
    reader = {"position_scheme": "spine-block-segment-v2-reader-model", "sections": sections, "segment_uid_index": index,
              "chapters": [{"index": chapter["chapter_index"], "chapter_uid": chapter["chapter_uid"],
                            "title": chapter["chapter_title"], "path": chapter["chapter_href"],
                            "href": chapter["chapter_href"], "block_index": 0,
                            "navigation": build_navigation_target(path=chapter["chapter_href"],
                                segment_no=chapter["start_segment_no"],
                                segment_no_index={str(v["segmentNo"]): {**v, "segmentUid": uid} for uid, v in index.items()})}
                           for chapter in chapters],
              "spine_paths": [section["path"] for section in sections]}
    monkeypatch.setattr(project_service, "load_book", lambda *a, **k: {"id": "book", "title": "Test", "metadata": {"author": "A"}})
    monkeypatch.setattr(project_service, "get_book_paths", lambda _: paths)
    from app.services import timeline_service
    monkeypatch.setattr(timeline_service, "get_timeline_uid_index", lambda _: {})
    character_cast = {"narrator": {"name": "나레이터", "ref_audio": "private/voice.wav"}}
    monkeypatch.setattr(character_cast_service, "get_character_cast_index", lambda _: character_cast)
    monkeypatch.setattr(chapter_range_service, "get_chapter_segment_ranges", lambda _: chapters)
    monkeypatch.setattr(reader_document_service, "_build_reader_document_locked", lambda _: reader)
    monkeypatch.setattr(segment_service, "select_tts_segments", lambda _: items)
    monkeypatch.setattr(segment_service, "get_segments", lambda _: items)
    monkeypatch.setattr(tts_rules_service, "resolve_tts_rules", lambda _: ({}, {}))
    monkeypatch.setattr(tts_rules_service, "prepare_tts_rule_application", lambda *_: {})
    monkeypatch.setattr(tts_rules_service, "apply_prepared_tts_rules", lambda item, **kwargs: item)
    monkeypatch.setattr(app_config_service, "get_app_config", lambda: {"app_settings": {"tts": {"sameSpeakerPauseMs": 50, "paragraphBreakPauseMs": 75, "speakerChangePauseMs": 100}}})
    renders = []
    def render(output, assembly, manifest_items):
        renders.append(output.name)
        output.write_bytes(b"OggS-test-audio")
    monkeypatch.setattr(packages, "_render_opus", render)
    return SimpleNamespace(paths=paths, items=items, chapters=chapters, renders=renders, reader=reader, character_cast=character_cast,
                           output=library_home / "exports")


def test_notes_belong_to_imported_version_and_missing_file_blocks_import(project):
    from app.routes.books import get_book_notes

    first = Path(packages.export_package("book", [], project.output)["path"])
    packages.import_package(first)
    assert "notes_file" not in library.get_package_manifest("package:book")
    notes = project.paths.project_dir / "notes.md"
    notes.write_text("## 정리\n- **두 사람**", encoding="utf-8-sig")
    assert get_book_notes("package:book") == {"text": ""}
    second = Path(packages.export_package("book", [], project.output)["path"])
    with zipfile.ZipFile(second) as archive:
        assert json.loads(archive.read("manifest.json"))["notes_file"] == "notes.md"
        assert json.loads(archive.read("reader.json"))["notes_file"] == "notes.md"
        assert archive.read("notes.md") == notes.read_bytes()
        broken = project.output / "broken.abk"
        with zipfile.ZipFile(broken, "w") as invalid:
            for name in archive.namelist():
                if name != "notes.md":
                    invalid.writestr(name, archive.read(name))
    with pytest.raises(ValueError, match="notes missing"):
        packages.import_package(broken)
    assert get_book_notes("package:book") == {"text": ""}
    packages.import_package(second)
    notes.write_text("", encoding="utf-8")
    assert get_book_notes("package:book") == {"text": "## 정리\n- **두 사람**"}


def test_partial_export_import_expands_same_book_and_preserves_records(project):
    originals = {path: path.read_bytes() for path in project.paths.audio_segments_dir.iterdir()}
    first = packages.export_package("book", ["chapter-0"], project.output)
    assert Path(first["path"]).name == "book-v1.abk"
    history = json.loads((project.paths.metadata_dir / "package_exports.json").read_text(encoding="utf-8"))
    location = json.loads((project.paths.workspace_dir / "package_export_location.json").read_text(encoding="utf-8"))
    assert history["schema_version"] == 3 and "archive" not in history and "sources" not in history
    assert location == {"version": first["package_version"], "archive": first["path"]}
    imported = packages.import_package(Path(first["path"]))
    entry_id = imported["book"]["id"]
    assert entry_id == "package:book"
    assert not imported["book"]["can_produce"]
    assert len(packages.get_package_reader(entry_id)["chapters"]) == 2
    bookmark = {"id": "bm1", "segment_uid": project.items[1]["segment_uid"], "note": "remember"}
    library.put_record("book", "bookmark", "bm1", bookmark)
    library.put_record("book", "playback", "position", {"segment_uid": bookmark["segment_uid"], "offset_ms": 30})
    library.put_record("book", "settings", "player", {"playbackRate": 1.25})
    records = {kind: library.get_records("book", kind) for kind in ("bookmark", "playback", "settings")}
    second = packages.export_package("book", ["chapter-1"], project.output)
    assert len(project.renders) == 2  # earlier chapter is copied, not re-encoded
    result = packages.import_package(Path(second["path"]))
    assert result["updated"] and result["book"]["id"] == entry_id
    assert len(packages.get_package_reader(entry_id)["chapters"]) == 2
    assert len(library.list_package_books()) == 1
    assert {kind: library.get_records("book", kind) for kind in records} == records
    assert not Path(first["path"]).exists()  # superseded by the cumulative v2
    assert {path: path.read_bytes() for path in originals} == originals
    assert not list(project.paths.runtime_cache_dir.rglob("*.wav"))
    # Playback/read sources are the imported version, independent of production.
    for file in project.paths.audio_segments_dir.iterdir():
        file.unlink()
    assert len(packages.get_package_reader(entry_id)["segment_uid_index"]) == 4
    assert (library.get_package_directory(entry_id) / "audio/chapter-0001.opus").is_file()


def test_package_cover_thumbnails_are_per_version_and_outside_the_archive(project):
    from PIL import Image
    from app.services.cover_service import get_cover_thumbnail_path

    project.paths.cover_image = project.paths.epub_contents_dir / "cover.png"
    for version, color in [(1, "blue"), (2, "red")]:
        Image.new("RGB", (800, 1200), color=color).save(project.paths.cover_image)
        archive = Path(packages.export_package("book", [f"chapter-{version - 1}"], project.output)["path"])
        packages.import_package(archive)
        with Image.open(get_cover_thumbnail_path("package:book", version)) as image:
            assert image.size == (360, 540)
            assert image.getpixel((0, 0))[2 if color == "blue" else 0] > 250
        assert not packages.import_package(archive)["updated"]
    with Image.open(get_cover_thumbnail_path("package:book", 1)) as old:
        assert old.getpixel((0, 0))[2] > 250


def test_package_shelf_migrates_and_reuses_position_across_offset_and_rate_changes(project, monkeypatch):
    archive = Path(packages.export_package("book", ["chapter-0", "chapter-1"], project.output)["path"])
    packages.import_package(archive)
    uid = project.items[2]["segment_uid"]
    with library.database() as db:
        db.execute("DROP TABLE package_shelf")
        db.execute("PRAGMA user_version=1")
    library.put_record("book", "playback", "position", {"segment_uid": uid, "offset_ms": 0})
    first = library.list_package_books()[0]
    assert first["listening"]["percent"] == 50 and first["listening"]["has_position"]
    library.put_record("book", "settings", "favorite", {"favorite": True})
    library.put_record("book", "settings", "player", {"playbackRate": 2})
    library.put_record("book", "playback", "position", {"segment_uid": uid, "offset_ms": 30})
    with monkeypatch.context() as cached:
        cached.setattr(library, "_package_summary", lambda *_: pytest.fail("read unchanged manifest"))
        updated = library.list_package_books()[0]
    assert updated["favorite"] and updated["imported_at"] == first["imported_at"]
    assert updated["listening"]["remaining_ms"] == round((first["listening"]["remaining_ms"] - 30) / 2)
    library.put_record("book", "playback", "position", {"segment_uid": "gone", "offset_ms": 0})
    assert not library.list_package_books()[0]["listening"]["position_resolved"]
    library.remove_package("package:book")
    assert not library.list_package_books()
    packages.import_package(archive)
    restored = library.list_package_books()[0]
    assert restored["favorite"] and restored["listening"]["percent"] is None


def test_reading_only_export_needs_no_labels_or_tts_and_audio_upgrade_preserves_uid_records(project, monkeypatch):
    from app.services import library_read_service

    def forbidden(*args):
        raise AssertionError("Reading export must not compose TTS or require a cast")

    with monkeypatch.context() as reading:
        reading.setattr(character_cast_service, "get_character_cast_index", forbidden)
        reading.setattr(segment_service, "select_tts_segments", forbidden)
        reading.setattr(tts_rules_service, "resolve_tts_rules", forbidden)
        first = packages.export_package("book", [], project.output)
    assert first["audio_chapter_count"] == first["duration_ms"] == 0
    assert not project.renders
    packages.import_package(Path(first["path"]))
    listening = library.list_package_books()[0]["listening"]
    assert listening["total_ms"] == 0 and listening["percent"] is listening["remaining_ms"] is None
    manifest = library.get_package_manifest("package:book")
    assert manifest["schema_version"] == 3
    assert all("audio_file" not in chapter for chapter in manifest["chapters"])
    assert all("start_ms" not in item for chapter in manifest["chapters"] for item in chapter["items"])
    assert library_read_service.get_playback("package:book")["media"] == []
    assert all(not item["playable"] for item in library_read_service.get_package_segments("package:book"))
    with pytest.raises(HTTPException) as no_audio:
        library_read_service.get_audio_path("package:book", "chapter-0")
    assert no_audio.value.status_code == 404
    uid = project.items[1]["segment_uid"]
    library.put_record("book", "reading", "current", {"segment_uid": uid})
    library.put_record("book", "scrap", "keep", {"segment_uid": uid})
    before = {kind: library.get_records("book", kind) for kind in ("reading", "scrap")}
    second = packages.export_package("book", ["chapter-0"], project.output)
    assert second["package_version"] == 2 and second["audio_chapter_count"] == 1
    packages.import_package(Path(second["path"]))
    listening = library.list_package_books()[0]["listening"]
    assert listening["percent"] == 0 and not listening["has_position"]
    assert {kind: library.get_records("book", kind) for kind in before} == before
    assert len(library_read_service.get_playback("package:book")["media"]) == 1


def test_reading_chapters_can_be_removed_but_audio_cannot(project, tmp_path):
    first = packages.export_package("book", ["chapter-0"], project.output)
    packages.import_package(Path(first["path"]))
    # Rebuild the document without its text-only second chapter.
    project.chapters.pop()
    project.reader["chapters"].pop()
    project.reader["sections"].pop()
    project.reader["spine_paths"].pop()
    for item in project.items[2:]:
        project.reader["segment_uid_index"].pop(item["segment_uid"])
    del project.items[2:]
    second = packages.export_package("book", [], project.output)
    packages.import_package(Path(second["path"]))
    assert len(library.get_package_manifest("package:book")["chapters"]) == 1
    changed = tmp_path / "lost-audio.abk"
    with zipfile.ZipFile(second["path"]) as source, zipfile.ZipFile(changed, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(data)
                manifest["package_version"] += 1
                chapter = manifest["chapters"][0]
                for key in ("audio_file", "subtitle_file", "duration_ms"):
                    del chapter[key]
                for item in chapter["items"]:
                    for key in ("start_ms", "end_ms", "duration_ms"):
                        del item[key]
                data = json.dumps(manifest).encode()
            target.writestr(name, data)
    with pytest.raises(HTTPException) as lost:
        packages.import_package(changed)
    assert lost.value.status_code == 409
    assert library.get_package_manifest("package:book")["package_version"] == 2


def test_visual_frontmatter_and_scene_break_are_readable_without_audio(project):
    project.reader["chapters"].insert(0, {"index": -0.5, "title": "Cover", "path": "cover.xhtml",
        "href": "cover.xhtml", "block_index": 0, "source": "visual_frontmatter",
        "navigation": {"kind": "path", "path": "cover.xhtml"}})
    # Reader/manifest order is integer in production: visual frontmatter 0, body 1...
    for index, chapter in enumerate(project.reader["chapters"]):
        chapter["index"] = index
    project.reader["spine_paths"].insert(0, "cover.xhtml")
    project.reader["sections"].insert(0, {"path": "cover.xhtml", "html": '<img data-reader-block-index="0" src="cover.png">'})
    project.items[1].update(text_kind="scene_break", skip_tts=True)
    result = packages.export_package("book", [], project.output)
    packages.import_package(Path(result["path"]))
    manifest = library.get_package_manifest("package:book")
    assert manifest["chapters"][0]["chapter_uid"] == "visual_frontmatter"
    assert manifest["chapters"][0]["items"] == []
    assert manifest["chapters"][1]["items"][1]["skip_tts"]
    assert manifest["chapters"][1]["items"][1]["text_kind"] == "scene_break"
    reader = packages.get_package_reader("package:book")
    assert "cover.png" in reader["sections"][0]["html"]
    assert reader["chapters"][0]["range"]["start_segment_no"] is None


def test_schema2_audio_package_still_imports_and_upgrades(project, tmp_path):
    exported = packages.export_package("book", ["chapter-0", "chapter-1"], project.output)
    legacy = tmp_path / "schema2.abk"
    with zipfile.ZipFile(exported["path"]) as source, zipfile.ZipFile(legacy, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(data)
                manifest["schema_version"] = 2
                data = json.dumps(manifest).encode()
            target.writestr(name, data)
    packages.import_package(legacy)
    upgraded = packages.export_package("book", [], project.output, legacy)
    packages.import_package(Path(upgraded["path"]))
    assert library.get_package_manifest("package:book")["schema_version"] == 3


def test_repeated_import_and_older_version_do_not_reset_state(project):
    first = packages.export_package("book", ["chapter-0"], project.output)
    packages.import_package(Path(first["path"]))
    assert packages.import_package(Path(first["path"]))["updated"] is False
    legacy = project.output / "book-v1.audiobook"
    shutil.copy2(first["path"], legacy)
    assert packages.import_package(legacy)["updated"] is False
    second = packages.export_package("book", ["chapter-1"], project.output)
    packages.import_package(Path(second["path"]))
    with pytest.raises(HTTPException) as caught:
        packages.import_package(legacy)
    assert caught.value.status_code == 409
    assert library.get_package_manifest("package:book")["package_version"] == 2


@pytest.mark.parametrize("member", ["audio/chapter-0001.opus", "reader.json"])
@pytest.mark.parametrize("remove_entry", [False, True])
def test_same_version_changed_files_are_rejected_without_changing_installed_data(project, tmp_path, member, remove_entry):
    exported = packages.export_package("book", ["chapter-0"], project.output)
    packages.import_package(Path(exported["path"]))
    root = library.get_package_directory("package:book")
    original_bytes = (root / member).read_bytes()
    library.put_record("book", "bookmark", "keep", {"id": "keep"})
    if remove_entry:
        library.remove_package("package:book")
    changed = tmp_path / "changed.abk"
    with zipfile.ZipFile(exported["path"]) as source, zipfile.ZipFile(changed, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == member:
                if member.endswith(".json"):
                    reader = json.loads(data)
                    reader["sections"][0]["html"] = "<p>Changed text</p>"
                    data = json.dumps(reader).encode("utf-8")
                else:
                    data = b"OggS-other-data"
            target.writestr(name, data)
    with pytest.raises(HTTPException) as caught:
        packages.import_package(changed)
    assert caught.value.status_code == 409
    assert (root / member).read_bytes() == original_bytes
    assert library.get_record("book", "bookmark", "keep")["id"] == "keep"
    assert library.has_package("book") is (not remove_entry)


def test_export_failure_preserves_previous_package_and_publication_counter(project, monkeypatch):
    first = packages.export_package("book", ["chapter-0"], project.output)
    previous = Path(first["path"]).read_bytes()
    history = (project.paths.metadata_dir / "package_exports.json").read_bytes()
    def fail(*args):
        raise RuntimeError("encoder failed")
    monkeypatch.setattr(packages, "_render_opus", fail)
    with pytest.raises(RuntimeError, match="encoder failed"):
        packages.export_package("book", ["chapter-1"], project.output)
    assert Path(first["path"]).read_bytes() == previous
    assert (project.paths.metadata_dir / "package_exports.json").read_bytes() == history
    assert not (project.output / "book-v2.abk").exists()


@pytest.mark.parametrize("failed_write", ["write_json", "write_text_atomic"])
def test_export_history_failure_allows_retry_without_version_collision(project, monkeypatch, failed_write):
    from app.services import package_export_history_service as history_service

    first = packages.export_package("book", ["chapter-0"], project.output)
    previous = Path(first["path"]).read_bytes()
    history_path = project.paths.metadata_dir / "package_exports.json"
    previous_history = history_path.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("synthetic history disk failure")

    with monkeypatch.context() as fault:
        fault.setattr(history_service, failed_write, fail)
        with pytest.raises(OSError, match="synthetic history disk failure"):
            packages.export_package("book", ["chapter-1"], project.output)
    assert Path(first["path"]).read_bytes() == previous
    assert history_path.read_bytes() == previous_history
    retried = packages.export_package("book", ["chapter-1"], project.output)
    assert retried["package_version"] == 2 and retried["chapter_count"] == 2
    packages.import_package(Path(retried["path"]))
    assert set(packages.get_package_reader("package:book")["segment_uid_index"]) == {
        item["segment_uid"] for item in project.items
    }


def test_export_superseded_file_lock_reports_success_and_preserves_new_package(project, monkeypatch, caplog):
    first = packages.export_package("book", ["chapter-0"], project.output)
    old_path = Path(first["path"])
    old_bytes = old_path.read_bytes()
    unlink = Path.unlink

    def locked(path, *args, **kwargs):
        if path == old_path:
            raise PermissionError("synthetic superseded file lock")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "unlink", locked)
        second = packages.export_package("book", ["chapter-1"], project.output)
    assert old_path.read_bytes() == old_bytes
    assert second["package_version"] == 2
    assert str(old_path) in caplog.text and "synthetic superseded file lock" in caplog.text
    assert packages.read_export_history(project.paths)["version"] == 2
    packages.import_package(Path(second["path"]))
    third = packages.export_package("book", [], project.output)
    assert third["package_version"] == 3 and third["reused_chapter_count"] == 2
    assert not old_path.exists()


def test_export_history_and_rollback_failure_keeps_archive_for_explicit_recovery(project, monkeypatch):
    from app.services import package_export_history_service as history_service

    first = packages.export_package("book", ["chapter-0"], project.output)
    previous = Path(first["path"]).read_bytes()
    pending = project.output / "book-v2.abk"
    unlink = Path.unlink

    def disk_failure(*args, **kwargs):
        raise OSError("synthetic history disk failure")

    def locked(path, *args, **kwargs):
        if path == pending:
            raise PermissionError("synthetic rollback file lock")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(history_service, "write_text_atomic", disk_failure)
        fault.setattr(Path, "unlink", locked)
        with pytest.raises(PermissionError, match="synthetic rollback file lock") as caught:
            packages.export_package("book", ["chapter-1"], project.output)
    assert "synthetic history disk failure" in str(caught.value.__context__)
    assert Path(first["path"]).read_bytes() == previous
    pending_bytes = pending.read_bytes()
    with pytest.raises(HTTPException) as conflict:
        packages.export_package("book", ["chapter-1"], project.output)
    assert conflict.value.status_code == 409 and "base package" in conflict.value.detail
    assert pending.read_bytes() == pending_bytes
    recovered = packages.export_package("book", [], project.output, pending)
    assert recovered["package_version"] == 3 and recovered["reused_chapter_count"] == 2
    packages.import_package(Path(recovered["path"]))
    assert set(packages.get_package_reader("package:book")["segment_uid_index"]) == {item["segment_uid"] for item in project.items}


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("failure", ["publication", "commit"])
def test_import_failure_retry_preserves_files_and_listening_records(project, monkeypatch, installed, failure):
    if installed:
        first = packages.export_package("book", ["chapter-0"], project.output)
        packages.import_package(Path(first["path"]))
    uid = project.items[1]["segment_uid"]
    for kind, record_id, value in [
        ("playback", "position", {"segment_uid": uid, "offset_ms": 30}),
        ("bookmark", "keep", {"id": "keep", "segment_uid": uid, "offset_ms": 10, "note": "remember"}),
        ("settings", "player", {"playbackRate": 1.25}),
    ]:
        library.put_record("book", kind, record_id, value)
    with library.database() as connection:
        records_before = [tuple(row) for row in connection.execute("SELECT * FROM listening_records ORDER BY kind")]
        catalog_before = [tuple(row) for row in connection.execute("SELECT * FROM packages")]
    old_files = {path: path.read_bytes() for path in library.LIBRARY_ROOT.rglob("*") if path.is_file()}
    exported = packages.export_package("book", ["chapter-0", "chapter-1"], project.output)
    destination = library.LIBRARY_ROOT / "book" / "versions" / str(exported["package_version"])
    connect = sqlite3.connect

    def fail_publication(*args):
        raise PermissionError("synthetic import publication lock")

    def commit_failure(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_authorizer(lambda action, first, *_:
            sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_TRANSACTION and first == "COMMIT" else sqlite3.SQLITE_OK)
        return connection

    with monkeypatch.context() as fault:
        if failure == "commit":
            fault.setattr(library.sqlite3, "connect", commit_failure)
            error, message = sqlite3.DatabaseError, "not authorized"
        else:
            fault.setattr(packages, "replace_with_retry", fail_publication)
            error, message = PermissionError, "synthetic import publication lock"
        with pytest.raises(error, match=message):
            packages.import_package(Path(exported["path"]))
    # Every database() call opens a new connection, including these recovery reads.
    with library.database() as connection:
        assert [tuple(row) for row in connection.execute("SELECT * FROM packages")] == catalog_before
        assert [tuple(row) for row in connection.execute("SELECT * FROM listening_records ORDER BY kind")] == records_before
    assert {path: path.read_bytes() for path in old_files} == old_files
    assert destination.exists() is (failure == "commit")
    orphan_files = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in destination.rglob("*") if path.is_file()}
    if failure == "commit":
        changed = project.output / "conflicting.abk"
        with zipfile.ZipFile(exported["path"]) as original, zipfile.ZipFile(changed, "w") as archive:
            for name in original.namelist():
                data = b"OggS-conflict" if name.endswith(".opus") else original.read(name)
                archive.writestr(name, data)
        with pytest.raises(HTTPException) as conflict:
            packages.import_package(changed)
        assert conflict.value.status_code == 409
        with library.database() as connection:
            assert [tuple(row) for row in connection.execute("SELECT * FROM packages")] == catalog_before
    retried = packages.import_package(Path(exported["path"]))
    assert retried["updated"] is installed
    assert packages.import_package(Path(exported["path"]))["updated"] is False
    assert {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in orphan_files} == orphan_files
    with library.database() as connection:
        assert [tuple(row) for row in connection.execute("SELECT * FROM listening_records ORDER BY kind")] == records_before
    assert library.get_record("book", "playback", "position")["segment_uid"] == uid
    assert set(packages.get_package_reader("package:book")["segment_uid_index"]) == {item["segment_uid"] for item in project.items}


def test_incomplete_chapter_fails_before_encoding(project):
    project.chapters[1]["export_ready"] = False
    with pytest.raises(HTTPException) as caught:
        packages.export_package("book", ["chapter-1"], project.output)
    assert caught.value.status_code == 409 and project.renders == []


def test_invalid_import_preserves_installed_package_and_bookmarks(project, tmp_path):
    result = packages.export_package("book", ["chapter-0"], project.output)
    packages.import_package(Path(result["path"]))
    library.put_record("book", "bookmark", "bm1", {"id": "bm1", "segment_uid": project.items[0]["segment_uid"]})
    before = library.get_records("book", "bookmark")
    broken = tmp_path / "broken.audiobook"
    with zipfile.ZipFile(result["path"]) as original, zipfile.ZipFile(broken, "w") as output:
        for name in original.namelist():
            if name.endswith(".opus"):
                continue
            output.writestr(name, original.read(name))
    with pytest.raises(ValueError, match="media missing"):
        packages.import_package(broken)
    assert library.get_package_manifest("package:book")["package_version"] == 1
    assert library.get_records("book", "bookmark") == before


def test_metadata_changes_reuse_audio_and_freeze_new_text(project):
    packages.export_package("book", ["chapter-0"], project.output)
    project.items[0]["text"] = "표시용 텍스트 수정"
    project.character_cast["narrator"]["name"] = "화자 표시 이름 수정"
    result = packages.export_package("book", ["chapter-0"], project.output)
    assert len(project.renders) == 1
    with zipfile.ZipFile(result["path"]) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["chapters"][0]["items"][0]["text"] == "표시용 텍스트 수정"
    assert manifest["chapters"][0]["items"][0]["speaker_name"] == "화자 표시 이름 수정"
    assert "private/voice.wav" not in json.dumps(manifest)
    packages.import_package(Path(result["path"]))
    project.character_cast.clear()
    from app.services.library_read_service import get_package_segments, get_playback
    assert get_playback("package:book")["media"][0]["items"][0]["speaker_name"] == "화자 표시 이름 수정"
    assert get_package_segments("package:book")[0]["speaker_name"] == "화자 표시 이름 수정"


def test_reordering_and_pause_changes_reuse_original_wavs(project):
    from app.services.audio_assembly_service import build_export_manifest, write_export_wav
    originals = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in project.paths.audio_segments_dir.iterdir()}
    selected = project.items[:2]
    first = build_export_manifest(project_segments_dir=project.paths.audio_segments_dir, items=selected)
    reordered = [{**item, "segment_no": number + 90} for number, item in enumerate(reversed(selected))]
    changed = build_export_manifest(project_segments_dir=project.paths.audio_segments_dir, items=reordered,
                                    same_speaker_pause_ms=900, paragraph_break_pause_ms=900, speaker_change_pause_ms=900)
    assert [item["segment_uid"] for item in changed["items"]] == [item["segment_uid"] for item in reversed(first["items"])]
    assert changed["items"][1]["start_ms"] > first["items"][1]["start_ms"]
    sample_rate, duration_ms = write_export_wav(project.output / "assembly.wav", changed["items"])
    assert sample_rate == 48000 and duration_ms == changed["items"][-1]["end_ms"]
    assert {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in originals} == originals


def test_assets_exclude_unselected_source_text_and_old_audio_urls_stay_pinned(project):
    from app.services.library_read_service import get_audio_path, get_playback
    (project.paths.epub_contents_dir / "chapter-1.xhtml").write_text("unselected text", encoding="utf-8")
    (project.paths.epub_contents_dir / "book.css").write_text("p { color: black; }", encoding="utf-8")
    first = packages.export_package("book", ["chapter-0"], project.output)
    packages.import_package(Path(first["path"]))
    old_url = get_playback("package:book")["media"][0]["audio_url"]
    assert "version=1" in old_url
    old_path = get_audio_path("package:book", "chapter-0", 1)
    second = packages.export_package("book", ["chapter-1"], project.output)
    packages.import_package(Path(second["path"]))
    assert get_audio_path("package:book", "chapter-0", 1) == old_path
    with zipfile.ZipFile(second["path"]) as archive:
        assert "assets/book.css" in archive.namelist()
        assert "assets/chapter-1.xhtml" not in archive.namelist()


def test_gzip_reader_exports_independent_package_with_original_assets(project, monkeypatch):
    from app.services import reader_cache_service
    from app.utils.jsonl import read_jsonl, write_jsonl

    monkeypatch.setattr(reader_cache_service, "get_book_paths", lambda _: project.paths)
    reader_cache_service.write_reader_cache("book", "viewer_document.json.gz", project.reader)
    reader_cache_service._memory_cache.clear()
    monkeypatch.setattr(reader_document_service, "_build_reader_document_locked",
                        lambda book_id: reader_cache_service.read_reader_cache(book_id, "viewer_document.json.gz"))
    segment_path = project.paths.source_dir / "segments.jsonl.gz"
    write_jsonl(segment_path, project.items)
    monkeypatch.setattr(segment_service, "select_tts_segments", lambda _: read_jsonl(segment_path))
    original_assets = {"cover.jpg": b"original-cover-bytes", "diagram.png": b"original-diagram-bytes",
                       "font.otf": b"original-font-bytes", "book.css": b"p { color: black; }"}
    for name, data in original_assets.items():
        (project.paths.epub_contents_dir / name).write_bytes(data)
    project.paths.cover_image = project.paths.epub_contents_dir / "cover.jpg"
    exported = packages.export_package("book", ["chapter-0"], project.output)
    with zipfile.ZipFile(exported["path"]) as archive:
        assert "reader.json" in archive.namelist()
        assert not any(name.endswith(".gz") for name in archive.namelist())
        frozen = json.loads(archive.read("reader.json"))
        assert set(frozen["segment_uid_index"]) == {item["segment_uid"] for item in project.items}
        assert frozen["sections"][0]["html"] == project.reader["sections"][0]["html"]
        for name, data in original_assets.items():
            assert archive.read(f"assets/{name}") == data
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["cover_file"] == "assets/cover.jpg"
        assert "cover.jpg" not in archive.namelist()
    shutil.rmtree(project.paths.source_dir)
    shutil.rmtree(project.paths.runtime_cache_dir)
    packages.import_package(Path(exported["path"]))
    from app.services.library_read_service import get_reader, get_cover_path
    assert get_reader("package:book")["segment_uid_index"] == frozen["segment_uid_index"]
    assert get_cover_path("package:book").read_bytes() == original_assets["cover.jpg"]


def test_selected_package_reuses_audio_after_archive_move_and_lost_export_history(project, tmp_path):
    first = packages.export_package("book", ["chapter-0"], project.output)
    relocated = tmp_path / "selected.audiobook"
    shutil.copy2(first["path"], relocated)
    (project.paths.metadata_dir / "package_exports.json").unlink()
    plan = packages.preview_export("book", ["chapter-1"], relocated)
    assert plan["base_package"]["path"] == str(relocated)
    assert plan["package_version"] == 2 and plan["can_export"]
    assert plan["counts"] == {"reuse": 1, "rebuild": 0, "new": 1, "blocked": 0}
    assert plan["chapters"][0]["previously_exported"] and plan["chapters"][0]["included"]
    assert len(project.renders) == 1  # preview does not assemble or publish
    assert not (project.paths.metadata_dir / "package_exports.json").exists()
    result = packages.export_package("book", ["chapter-1"], project.output, relocated)
    assert result["reused_chapter_count"] == 1 and result["rendered_chapter_count"] == 1
    assert result["chapter_count"] == 2 and len(project.renders) == 2


def test_only_modified_chapter_is_reencoded_and_unmodified_audio_is_identical(project):
    first = packages.export_package("book", ["chapter-0", "chapter-1"], project.output)
    with zipfile.ZipFile(first["path"]) as before:
        unmodified = before.read("audio/chapter-0002.opus")
    item = project.items[0]
    audio = project.paths.audio_segments_dir / build_segment_audio_filename(item["segment_uid"], item["speaker"])
    stat = audio.stat()
    os.utime(audio, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    plan = packages.preview_export("book", [])
    assert plan["counts"] == {"reuse": 1, "rebuild": 1, "new": 0, "blocked": 0}
    result = packages.export_package("book", [], project.output)
    assert len(project.renders) == 3
    assert result["reused_chapter_count"] == result["rendered_chapter_count"] == 1
    with zipfile.ZipFile(result["path"]) as after:
        assert unmodified == after.read("audio/chapter-0002.opus")


def test_stale_previously_exported_chapter_blocks_plan_even_when_not_selected(project):
    packages.export_package("book", ["chapter-0"], project.output)
    project.chapters[0]["needs_regen_count"] = 1
    plan = packages.preview_export("book", ["chapter-1"])
    assert not plan["can_export"] and plan["counts"]["blocked"] == 1
    assert plan["chapters"][0]["included"] and plan["chapters"][0]["action"] == "blocked"
    with pytest.raises(HTTPException):
        packages.export_package("book", ["chapter-1"], project.output)
    assert len(project.renders) == 1


def test_explicit_base_rejects_missing_file_and_another_book(project, tmp_path):
    with pytest.raises(HTTPException) as missing:
        packages.preview_export("book", None, tmp_path / "missing.audiobook")
    assert missing.value.status_code == 404
    wrong = tmp_path / "wrong.audiobook"
    with zipfile.ZipFile(wrong, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"schema_version": packages.PACKAGE_SCHEMA_VERSION, "book_id": "another"}))
    with pytest.raises(HTTPException) as mismatch:
        packages.preview_export("book", None, wrong)
    assert mismatch.value.status_code == 409 and not project.renders


def test_removed_default_base_is_reported_and_existing_chapters_still_included(project):
    first = packages.export_package("book", ["chapter-0"], project.output)
    Path(first["path"]).unlink()
    plan = packages.preview_export("book", ["chapter-1"])
    assert plan["warnings"] and not plan["base_package"]["available"]
    assert plan["counts"] == {"reuse": 0, "rebuild": 1, "new": 1, "blocked": 0}
    assert plan["package_version"] == 2 and plan["can_export"]


def test_assembly_pause_change_rebuilds_audio_without_touching_wavs(project, monkeypatch):
    packages.export_package("book", ["chapter-0"], project.output)
    originals = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in project.paths.audio_segments_dir.iterdir()}
    monkeypatch.setattr(app_config_service, "get_app_config", lambda: {"app_settings": {"tts": {
        "sameSpeakerPauseMs": 500, "paragraphBreakPauseMs": 750, "speakerChangePauseMs": 1000,
    }}})
    assert packages.preview_export("book", [])["counts"]["rebuild"] == 1
    result = packages.export_package("book", [], project.output)
    assert result["rendered_chapter_count"] == 1
    assert {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in originals} == originals


def test_scraps_share_the_book_record_and_bookmarks_stay_separate(project):
    from app.services import bookmark_service as marks

    entry_id = packages.import_package(Path(packages.export_package("book", ["chapter-0"], project.output)["path"]))["book"]["id"]
    uid = project.items[1]["segment_uid"]
    saved = marks.save_scrap(entry_id, {"segment_uid": uid, "text": "문장 2", "category": "UNKNOWN", "note": ""})["item"]
    # Same value shape as Readio: the chapter title is stored with the scrap.
    stored = library.get_record("book", "scrap", saved["id"])
    assert {key: stored[key] for key in ("segment_uid", "text", "chapter_title", "category", "note")} == {
        "segment_uid": uid, "text": "문장 2", "chapter_title": "챕터 0", "category": "UNKNOWN", "note": ""}
    assert saved["resolved_location"]["segment_no"] == 2
    # Scrapping the same sentence again edits it instead of adding a second scrap.
    again = marks.save_scrap(entry_id, {"segment_uid": uid, "text": "문장 2", "category": "AUDIO_ISSUE", "note": "발음"})
    assert len(again["items"]) == 1 and again["item"]["id"] == saved["id"] and again["item"]["category"] == "AUDIO_ISSUE"
    assert marks.update_scrap(entry_id, saved["id"], "UNKNOWN", "뜻")["items"][0]["note"] == "뜻"
    marks.add_bookmark(entry_id, {"segment_uid": uid, "text": "문장 2", "offset_ms": 1200})
    assert marks.get_marks(entry_id, "bookmark")["items"][0]["offset_ms"] == 1200
    assert len(marks.get_marks(entry_id, "bookmark")["items"]) == 1
    assert marks.delete_mark(entry_id, "scrap", saved["id"])["items"] == []
    assert len(marks.get_marks(entry_id, "bookmark")["items"]) == 1


def test_scrap_category_preserves_phone_note_until_explicitly_cleared(project, monkeypatch):
    from app.routes.bookmarks import ScrapPayload, ScrapEditPayload, post_scrap_route, patch_scrap_route
    from app.services import listening_sync_service as sync
    from app.utils.files import write_json

    monkeypatch.setattr(sync, "SYNC_ROOT", project.output / "sync")
    monkeypatch.setattr(sync, "DEVICE_PATH", project.output / "device.json")
    entry = packages.import_package(Path(packages.export_package("book", [], project.output)["path"]))["book"]["id"]
    uid = project.items[0]["segment_uid"]
    value = {"id": "phone", "segment_uid": uid, "text": "문장 1", "chapter_title": "챕터 0",
             "created_at": "2026-12-10T00:00:00Z", "category": "UNKNOWN", "note": "메모"}
    write_json(sync.SYNC_ROOT / "phone.json", {"schema_version": 2, "device_id": "phone", "records": [
        {"book_id": "book", "kind": "scrap", "record_id": "phone", "value": value,
         "updated_at": "2026-12-10T00:00:00.000000+00:00", "deleted": 0}]})
    assert sync.sync_state()["status"] == "synced"
    for category in ("UNKNOWN", "AUDIO_ISSUE"):
        item = post_scrap_route(entry, ScrapPayload(segment_uid=uid, category=category))["item"]
        assert (item["id"], item["note"], item["category"]) == ("phone", "메모", category)
    assert sync.sync_state()["status"] == "synced"
    own = next(path for path in sync.SYNC_ROOT.glob("*.json") if path.name != "phone.json")
    assert json.loads(own.read_bytes())["records"][0]["value"] == {**value, "category": "AUDIO_ISSUE"}
    assert post_scrap_route(entry, ScrapPayload(segment_uid=uid, note=""))["item"]["note"] == ""
    post_scrap_route(entry, ScrapPayload(segment_uid=uid, note="새 메모"))
    assert patch_scrap_route(entry, "phone", ScrapEditPayload(category="UNKNOWN", note=""))["items"][0]["note"] == ""
    new = post_scrap_route(entry, ScrapPayload(segment_uid=project.items[1]["segment_uid"]))["item"]
    assert (new["category"], new["note"]) == ("UNKNOWN", "")


def test_newer_position_on_another_sentence_waits_for_a_choice(project, monkeypatch):
    from app.services import listening_sync_service as sync
    from app.utils.files import write_json

    monkeypatch.setattr(sync, "SYNC_ROOT", project.output / "sync")
    monkeypatch.setattr(sync, "DEVICE_PATH", project.output / "device.json")
    packages.import_package(Path(packages.export_package("book", ["chapter-0"], project.output)["path"]))
    first, second = (item["segment_uid"] for item in project.items[:2])
    stamp = lambda second_: f"2026-09-17T00:00:{second_:02d}.000000+00:00"
    monkeypatch.setattr(library, "now_iso", lambda: stamp(1))
    library.put_record("book", "playback", "position", {"segment_uid": first, "offset_ms": 0}, updated_at=stamp(1))

    def phone(uid, at, book="book"):
        write_json(sync.SYNC_ROOT / "readio.json", {"schema_version": 2, "device_id": "readio", "records": [
            {"book_id": book, "kind": "playback", "record_id": "position", "updated_at": stamp(at), "deleted": 0,
             "value": {"segment_uid": uid, "offset_ms": 0}}]})

    phone(second, 2)
    result = sync.sync_state()
    assert [(c["current"], c["cloud"]) for c in result["conflicts"]] == [("25.0% · 세그먼트 1", "50.0% · 세그먼트 2")]
    assert library.get_record("book", "playback", "position")["segment_uid"] == first
    conflict = result["conflicts"][0]
    assert sync.choose_position("book", "cloud", conflict["value"], conflict["updated_at"])["conflicts"] == []
    assert library.get_record("book", "playback", "position")["segment_uid"] == second

    phone(first, 3)
    assert len(sync.sync_state()["conflicts"]) == 1
    # Keeping this PC's position restamps it, so the phone's older copy no longer wins.
    assert sync.choose_position("book", "current", {}, stamp(3))["conflicts"] == []
    assert library.get_record("book", "playback", "position")["segment_uid"] == second
    # Books that are not on this PC take the newer position without asking.
    phone(first, 4, book="elsewhere")
    assert sync.sync_state()["conflicts"] == []
    assert library.get_record("elsewhere", "playback", "position")["segment_uid"] == first
