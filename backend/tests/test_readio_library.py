from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image

from app.services import audiobook_package_service as packages, readio_library_service as publisher
from app.services import project_service
from app.services import package_export_history_service as export_history
from app.utils.files import write_json
from test_audiobook_packages import library_home, project


@pytest.fixture
def publication(project, monkeypatch):
    paths = project.paths
    paths.project_dir = paths.source_dir.parent
    paths.segments_dir = paths.project_dir / "segments"
    paths.segments_dir.mkdir()
    paths.book_json = paths.project_dir / "book.json"
    paths.project_state_json = paths.project_dir / "project_state.json"
    paths.character_cast_json = paths.metadata_dir / "character_cast.json"
    paths.timeline_json = paths.project_dir / "timeline.json.gz"
    paths.speaker_labels_tsv = paths.segments_dir / "speaker_labels.tsv"
    paths.speaker_labels_tsv.write_text("segment_no\tspeaker\n" + "".join(f"{i}\tnarrator\n" for i in range(1, 5)))
    paths.book_json.write_text('{"id":"book","title":"Test"}')
    monkeypatch.setattr(publisher, "get_book_paths", lambda _: paths)
    monkeypatch.setattr(publisher, "LIBRARY_ROOT", paths.project_dir.parent / "readio_library")
    monkeypatch.setattr(publisher, "PROJECTS_DIR", paths.project_dir.parent)
    monkeypatch.setattr(publisher, "DATA_DIR", paths.project_dir.parent)
    monkeypatch.setattr(export_history, "DATA_DIR", paths.project_dir.parent)
    monkeypatch.setattr(packages, "distribution_version", export_history.distribution_version)
    return project


def publish(*book_ids):
    return list(publisher.publish_library(list(book_ids)))[-1]["result"]


def test_publish_catalog_skip_and_audio_upgrade_share_version_sequence(publication, tmp_path):
    root = publisher.LIBRARY_ROOT
    assert publish("book")["counts"] == {"published": 1, "planned": 0, "skipped": 0, "failed": 0, "preserved_audio_chapters": 0}
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["schema_version"] == 1
    entry = catalog["books"][0]
    assert entry == {"book_id": "book", "title": "Test", "author": "A", "package_version": 1,
                     "package_file": "book-v1.abk", "package_bytes": (root / "book-v1.abk").stat().st_size,
                     "cover_file": None, "chapter_count": 2, "audio_chapter_count": 2,
                     "character_count": 16, "source_signature": publisher.source_signature("book")}
    before = {path.name: path.stat().st_mtime_ns for path in root.iterdir()}
    assert not (publication.paths.metadata_dir / "package_exports.json").exists()
    assert not export_history.export_location_path(publication.paths).exists()
    assert publish("book")["counts"]["skipped"] == 1
    assert {path.name: path.stat().st_mtime_ns for path in root.iterdir()} == before
    ordinary = packages.export_package("book", ["chapter-0"], publication.output)
    assert ordinary["package_version"] == 2
    upgraded = publish("book")
    assert upgraded["books"][0]["package_version"] == 3
    assert upgraded["books"][0]["audio_chapter_count"] == 2
    assert not (root / "book-v1.abk").exists()
    assert Path(ordinary["path"]).is_file()
    assert len(publication.renders) == 3  # two first-publication chapters + one completed export
    with zipfile.ZipFile(root / "book-v3.abk") as archive:
        archive.extractall(tmp_path / "verified")
    assert packages.validate_package(tmp_path / "verified")["package_version"] == 3
    assert publish("book")["counts"]["skipped"] == 1
    assert export_history.read_export_history(publication.paths)["version"] == 2
    assert export_history.read_export_history(publication.paths)["archive"] == ordinary["path"]
    assert packages.export_package("book", ["chapter-1"], publication.output)["package_version"] == 4


def test_notes_change_publication_version_without_catalog_fields_or_new_audio(publication):
    notes = publication.paths.project_dir / "notes.md"
    first = publish("book")["books"][0]
    fields = publisher._catalog()["books"][0].keys()
    assert first["package_version"] == 1
    for version, text in enumerate(("# 요약", "긴 노트\n" * 5000, ""), start=2):
        notes.write_text(text, encoding="utf-8")
        result = publish("book")["books"][0]
        assert result["package_version"] == version
        assert publisher._catalog()["books"][0].keys() == fields
        with zipfile.ZipFile(result["path"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["schema_version"] == 3
            assert archive.read(manifest["notes_file"]) == notes.read_bytes()
        assert publish("book")["counts"]["skipped"] == 1
    notes.unlink()
    last = publish("book")["books"][0]
    assert last["package_version"] == 5
    with zipfile.ZipFile(last["path"]) as archive:
        assert "notes.md" not in archive.namelist()
        assert "notes_file" not in json.loads(archive.read("manifest.json"))
    assert len(publication.renders) == 2


def test_publish_only_removes_replaced_catalog_entry(publication, monkeypatch):
    root = publisher.LIBRARY_ROOT
    first = Path(publish("book")["books"][0]["path"])
    protected = [root / name for name in ("book-vol2-v1.abk", "book-v2.abk", "book-v10.abk")]
    for path in protected:
        path.write_bytes(b"other or newer")
    assert publish("book")["counts"]["skipped"] == 1
    assert first.exists() and all(path.exists() for path in protected)
    publication.paths.book_json.write_text('{"id":"book","title":"Changed"}')
    assert publish("book")["counts"]["failed"] == 1
    assert first.exists() and all(path.read_bytes() == b"other or newer" for path in protected)
    protected.pop(1).unlink()
    unlink = Path.unlink

    def locked(path, **kwargs):
        if path == first:
            raise PermissionError("locked")
        unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked)
    assert publish("book")["counts"]["published"] == 1
    assert first.exists() and publisher._catalog()["books"][0]["package_version"] == 2
    assert all(path.read_bytes() == b"other or newer" for path in protected)


def test_export_and_completed_package_match_exact_id_and_numeric_version(publication):
    root = publisher.DATA_DIR
    protected = [root / name for name in ("book-vol2-v1.abk", "book-v1-copy.abk")]
    for path in protected:
        path.write_bytes(b"other")
    assert publish("book")["counts"]["published"] == 1
    future = root / "book-v10.abk"
    future.write_bytes(b"future")
    old = Path(packages.export_package("book", [], root)["path"])
    packages.export_package("book", [], root)
    assert not old.exists() and future.read_bytes() == b"future"
    assert all(path.read_bytes() == b"other" for path in protected)


def test_distribution_is_allowed_as_base_but_never_as_export_destination(publication):
    root = publisher.LIBRARY_ROOT
    base = Path(publish("book")["books"][0]["path"])
    before = {p: p.read_bytes() for p in root.iterdir()}
    for folder in (root, root / "child", publication.output / ".." / root.name):
        with pytest.raises(HTTPException, match="발행 전용"):
            packages.export_package("book", [], folder)
    assert {p: p.read_bytes() for p in root.iterdir()} == before
    assert not (publication.paths.metadata_dir / "package_exports.json").exists()
    assert not export_history.export_location_path(publication.paths).exists()
    assert packages.export_package("book", [], publication.output, base)["package_version"] == 2
    assert base.read_bytes() == before[base]
    assert publish("book")["books"][0]["package_version"] == 3


def test_failed_catalog_write_preserves_previous_package_and_reports_each_book(publication, monkeypatch):
    root = publisher.LIBRARY_ROOT
    publish("book")
    original_catalog = (root / "catalog.json").read_bytes()
    publication.paths.book_json.write_text('{"id":"book","title":"Changed"}')
    write = publisher.write_json

    def fail_catalog(path, value):
        if path.name == "catalog.json":
            raise PermissionError("catalog is locked")
        return write(path, value)

    monkeypatch.setattr(publisher, "write_json", fail_catalog)
    result = publish("book", "second")
    assert result["counts"]["failed"] == 2
    assert result["books"][0]["error"] == "catalog is locked"
    assert result["books"][1]["book_id"] == "second" and result["books"][1]["error"]
    assert (root / "catalog.json").read_bytes() == original_catalog
    assert (root / "book-v1.abk").is_file()
    monkeypatch.setattr(publisher, "write_json", write)
    assert publish("book")["counts"]["published"] == 1
    assert len(list(root.glob("book-v*.abk"))) == 1


def test_phone_images_resolve_and_ordinary_export_keeps_original_bytes(publication, tmp_path):
    paths = publication.paths
    images = paths.epub_contents_dir / "images"
    images.mkdir()
    large = Image.effect_noise((2600, 1800), 70).convert("RGB")
    for name in ("cover.png", "css.png", "inline.png", "svg.png"):
        large.save(images / name)
    Image.new("RGB", (100, 100), "red").save(images / "small.png")
    Image.new("RGB", (300, 300), "white").save(images / "already.webp", "WEBP", lossless=True)
    (paths.epub_contents_dir / "style.css").write_text('p{background:url("images/css.png")}')
    (images / "standalone.svg").write_text('<svg><image href="svg.png"/></svg>')
    paths.cover_image = images / "cover.png"
    publication.reader["sections"][0]["asset_base_path"] = ""
    publication.reader["sections"][0]["html"] += (
        '<style>p{background:url(images/inline.png)}</style>'
        '<img src="images/cover.png"><svg><image xlink:href="images/cover.png"/></svg>'
        '<img src="images/small.png"><img src="images/already.webp">')
    originals = {path.relative_to(paths.epub_contents_dir).as_posix(): path.read_bytes() for path in images.iterdir()}
    ordinary = packages.export_package("book", [], publication.output)
    with zipfile.ZipFile(ordinary["path"]) as archive:
        for name, data in originals.items():
            assert archive.read("assets/" + name) == data
    result = publish("book")
    assert result["counts"]["published"] == 1
    with zipfile.ZipFile(result["books"][0]["path"]) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        reader = json.loads(archive.read("reader.json"))
        assert manifest["cover_file"] == "assets/images/cover.png.webp"
        body = reader["sections"][0]["html"]
        assert 'src="images/cover.png.webp"' in body and 'xlink:href="images/cover.png.webp"' in body
        assert "assets/images/cover.png" not in archive.namelist()
        with Image.open(io.BytesIO(archive.read(manifest["cover_file"]))) as image:
            assert image.format == "WEBP" and max(image.size) == 2048
        for name in ("css.png", "inline.png", "svg.png", "small.png", "already.webp", "standalone.svg"):
            assert archive.read("assets/images/" + name) == originals["images/" + name]
        archive.extractall(tmp_path / "verified")
    packages.validate_package(tmp_path / "verified")
    catalog = json.loads((publisher.LIBRARY_ROOT / "catalog.json").read_text(encoding="utf-8"))
    with Image.open(publisher.LIBRARY_ROOT / catalog["books"][0]["cover_file"]) as image:
        assert image.format == "JPEG" and max(image.size) == 480
    assert {path.relative_to(paths.epub_contents_dir).as_posix(): path.read_bytes() for path in images.iterdir()} == originals


def test_dry_run_reads_real_snapshot_without_writing_or_extracting(tmp_path, monkeypatch):
    from app.services.epub_chapter_service import CHAPTER_SCHEMA_VERSION
    from app.services.ruby_annotation_service import RUBY_SCHEMA_VERSION
    from app.services.segmentation_ruleset_service import build_segment_manifest, DEFAULT_SEGMENTATION_SETTINGS
    from app.utils.jsonl import write_jsonl

    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    monkeypatch.setattr(publisher, "LIBRARY_ROOT", tmp_path / "readio_library")
    monkeypatch.setattr(publisher, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(publisher, "DATA_DIR", tmp_path)
    monkeypatch.setattr(export_history, "DATA_DIR", tmp_path)
    paths = project_service.get_book_paths("book")
    model = {"schema_version": 2, "chapter_schema_version": CHAPTER_SCHEMA_VERSION, "ruby_schema_version": RUBY_SCHEMA_VERSION,
             "spine": [{"path": "body.xhtml", "include_in_reader": True, "include_in_segments": True,
                        "blocks": [{"block_index": 1, "content_kind": "text", "text_kind": "body", "text": "Hello."}]}],
             "reader_chapters": [{"chapter_uid": "chapter", "index": 0, "title": "Chapter", "path": "body.xhtml", "href": "body.xhtml", "block_index": 1}]}
    segments = [{"segment_uid": "seg_one", "segment_no": 1, "chapter_uid": "chapter", "text": "Hello.", "text_kind": "body",
                 "source": {"path": "body.xhtml", "block_index": 1, "sentence_index": 0, "text_start": 0, "text_end": 6}}]
    write_json(paths.book_json, {"id": "book", "title": "Book"})
    write_json(paths.document_model_json, model)
    write_jsonl(paths.segments_jsonl, segments)
    write_json(paths.segment_manifest_json, build_segment_manifest(segments=segments, document_model=model,
               segment_overrides={"schema_version": 1, "splits": []}, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS))
    with zipfile.ZipFile(paths.epub, "w") as epub:
        epub.writestr("body.xhtml", '<html><body><p>Hello.</p></body></html>')
    # Include an explicit failure to check the read-only report continues across books.
    write_json(tmp_path / "projects" / "broken" / "book.json", {"id": "broken", "title": "Broken"})
    before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in tmp_path.rglob("*") if path.is_file()}
    from unittest.mock import Mock
    catalog = Mock(wraps=publisher._catalog)
    candidates = Mock(wraps=packages.versioned_packages)
    monkeypatch.setattr(publisher, "_catalog", catalog)
    monkeypatch.setattr(packages, "versioned_packages", candidates)
    result = list(publisher.publish_library(dry_run=True))[-1]["result"]
    catalog.assert_called_once_with()
    candidates.assert_called_once_with(tmp_path)
    assert result["counts"] == {"planned": 1, "published": 0, "skipped": 0, "failed": 1, "preserved_audio_chapters": 0}
    assert result["books"][1]["error"] == "segments_missing"
    selected = list(publisher.publish_library(["book"], dry_run=True))[-1]["result"]
    assert selected["books"] == result["books"][:1]
    assert {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in tmp_path.rglob("*") if path.is_file()} == before
    assert not (tmp_path / "local").exists() and not publisher.LIBRARY_ROOT.exists()


def test_completed_package_relocated_to_data_root_keeps_signature(publication):
    archive = Path(packages.export_package("book", ["chapter-0"], publication.output)["path"])
    assert publish("book")["counts"]["published"] == 1
    archive.rename(publisher.DATA_DIR / archive.name)
    assert publish("book")["counts"]["skipped"] == 1


def test_missing_pc_wavs_reuse_portable_package_audio_subtitles_and_timestamps(publication, monkeypatch):
    import shutil
    from app.services import character_cast_service, tts_rules_service
    from app.services.package_export_history_service import export_location_path

    old = packages.export_package("book", ["chapter-0"], publication.output)
    portable = publisher.DATA_DIR / "book-v1.abk"
    shutil.copyfile(old["path"], portable)
    Path(old["path"]).unlink()
    export_location_path(publication.paths).unlink()  # another PC has only the portable ledger
    for item in publication.items[:2]:
        (publication.paths.audio_segments_dir / f"{item['segment_uid']}_narrator.wav").unlink()
    publication.chapters[0].update(export_ready=False, missing_audio_count=2, needs_regen_count=2)
    publication.chapters[1]["export_ready"] = False

    def forbidden(*args, **kwargs):
        raise AssertionError("Preserved audio must not require current voices or TTS rules")

    monkeypatch.setattr(character_cast_service, "get_character_cast_index", forbidden)
    monkeypatch.setattr(tts_rules_service, "resolve_tts_rules", forbidden)
    result = publish("book")
    assert result["counts"]["preserved_audio_chapters"] == 1
    assert result["counts"]["published"] == 1
    with zipfile.ZipFile(portable) as previous, zipfile.ZipFile(result["books"][0]["path"]) as current:
        old_chapter = json.loads(previous.read("manifest.json"))["chapters"][0]
        new_chapter = json.loads(current.read("manifest.json"))["chapters"][0]
        assert new_chapter["items"] == old_chapter["items"]
        assert current.read(new_chapter["audio_file"]) == previous.read(old_chapter["audio_file"])
        assert current.read(new_chapter["subtitle_file"]) == previous.read(old_chapter["subtitle_file"])
    assert len(publication.renders) == 1
    assert publish("book")["counts"]["skipped"] == 1


@pytest.mark.parametrize("change", ["reorder", "remove", "add", "no_base"])
def test_missing_wav_reuse_rejects_changed_chapter_or_missing_previous_package(publication, change):
    from app.services.package_export_history_service import export_location_path

    old = packages.export_package("book", ["chapter-0"], publication.output)
    (publication.paths.audio_segments_dir / f"{publication.items[0]['segment_uid']}_narrator.wav").unlink()
    publication.chapters[0].update(export_ready=False, needs_regen_count=1)
    if change == "reorder":
        publication.items[:2] = reversed(publication.items[:2])
    elif change == "remove":
        publication.items.pop(0)
        # The surviving item also has no local audio.
        (publication.paths.audio_segments_dir / f"{publication.items[0]['segment_uid']}_narrator.wav").unlink()
    elif change == "add":
        publication.items.insert(1, {**publication.items[0], "segment_uid": "new_sentence"})
    else:
        Path(old["path"]).unlink()
        export_location_path(publication.paths).unlink()
    result = publish("book")
    assert result["counts"]["failed"] == 1
    assert "no package has matching segment_uid order" in result["books"][0]["error"]
    assert not (publisher.LIBRARY_ROOT / "catalog.json").exists()


def test_regeneration_wait_preserves_prior_distribution_even_with_local_wavs(publication, monkeypatch):
    first = publish("book")["books"][0]
    with zipfile.ZipFile(first["path"]) as archive:
        before = {name: archive.read(name) for name in archive.namelist() if name.startswith("audio/")}
    publication.chapters[0]["needs_regen_count"] = 1
    publication.paths.speaker_labels_tsv.write_text("segment_no\tspeaker\n1\tchanged\n2\tchanged\n3\tnarrator\n4\tnarrator\n")

    def forbidden(*args, **kwargs):
        raise AssertionError("Unready audio must be preserved; unchanged ready audio must reuse Opus")

    monkeypatch.setattr(packages, "_render_opus", forbidden)
    result = publish("book")
    assert result["counts"]["published"] == 1 and result["counts"]["preserved_audio_chapters"] == 1
    with zipfile.ZipFile(result["books"][0]["path"]) as archive:
        assert {name: archive.read(name) for name in archive.namelist() if name.startswith("audio/")} == before
    assert not (publication.paths.metadata_dir / "package_exports.json").exists()
    assert not export_history.export_location_path(publication.paths).exists()


def test_failed_uid_preservation_keeps_existing_catalog_and_distribution(publication):
    first = publish("book")["books"][0]
    original = Path(first["path"]).read_bytes()
    catalog = (publisher.LIBRARY_ROOT / "catalog.json").read_bytes()
    publication.chapters[0]["needs_regen_count"] = 1
    publication.items[:2] = reversed(publication.items[:2])
    publication.paths.book_json.write_text('{"id":"book","title":"Changed document"}')
    result = publish("book")
    assert result["counts"]["failed"] == 1
    assert "matching segment_uid order" in result["books"][0]["error"]
    assert Path(first["path"]).read_bytes() == original
    assert (publisher.LIBRARY_ROOT / "catalog.json").read_bytes() == catalog


def test_completion_audio_is_preserved_when_previous_distribution_had_only_text(publication):
    for chapter in publication.chapters:
        chapter["export_ready"] = False
    assert publish("book")["books"][0]["audio_chapter_count"] == 0
    publication.chapters[0]["export_ready"] = True
    completed = packages.export_package("book", ["chapter-0"], publication.output)
    history_path = publication.paths.metadata_dir / "package_exports.json"
    location_path = export_history.export_location_path(publication.paths)
    records = {path: path.read_bytes() for path in (history_path, location_path)}
    publication.chapters[0]["needs_regen_count"] = 1
    result = publish("book")
    assert result["books"][0]["package_version"] == 3
    assert result["counts"]["preserved_audio_chapters"] == 1
    assert {path: path.read_bytes() for path in records} == records
    with zipfile.ZipFile(completed["path"]) as source, zipfile.ZipFile(result["books"][0]["path"]) as target:
        for name in source.namelist():
            if name.startswith("audio/"):
                assert target.read(name) == source.read(name)


def test_signature_tracks_only_relevant_settings_and_cast_voices(publication, monkeypatch):
    from app.services import app_config_service, reference_voice_service

    config = app_config_service.get_app_config()
    calls = []

    def settings():
        calls.append(1)
        return config

    monkeypatch.setattr(app_config_service, "get_app_config", settings)
    voices = [{"ref_audio": ref, "asset_fingerprint": "a", "ready": True} for ref in ("voice:used", "voice:other")]
    monkeypatch.setattr(reference_voice_service, "list_voice_library_items", lambda: voices)
    write_json(publication.paths.character_cast_json, {"items": [{"ref_audio": "voice:used"}]})
    assert publish("book")["counts"]["published"] == 1
    assert len(calls) == 1
    config["viewer_settings"] = {"theme": "dark"}
    config["app_settings"]["tts"]["irodoriWorkerCount"] = 3
    voices[1]["asset_fingerprint"] = "b"
    assert publish("book")["counts"]["skipped"] == 1
    config["app_settings"]["tts"]["sameSpeakerPauseMs"] += 10
    assert publish("book")["books"][0]["rendered_chapter_count"] == 2
    voices[0]["asset_fingerprint"] = "b"
    assert publish("book")["counts"]["published"] == 1
    assert len(calls) == 4


def test_text_only_signature_ignores_pauses_until_first_wav(publication, monkeypatch):
    from app.services import app_config_service

    config = app_config_service.get_app_config()
    monkeypatch.setattr(app_config_service, "get_app_config", lambda: config)
    for path in publication.paths.audio_segments_dir.glob("*.wav"):
        path.unlink()
    before = publisher.source_signature("book")
    config["app_settings"]["tts"]["speakerChangePauseMs"] += 10
    assert publisher.source_signature("book") == before
    (publication.paths.audio_segments_dir / "new.wav").touch()
    assert publisher.source_signature("book") != before


def test_ready_audio_wav_change_republishes_without_a_completed_export(publication):
    first = publish("book")
    assert first["books"][0]["audio_chapter_count"] == 2
    import os
    audio = next(publication.paths.audio_segments_dir.glob("*.wav"))
    stat = audio.stat()
    os.utime(audio, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    second = publish("book")
    assert second["books"][0]["rendered_chapter_count"] == 1
    assert second["books"][0]["reused_chapter_count"] == 1
    assert not (publication.paths.metadata_dir / "package_exports.json").exists()
