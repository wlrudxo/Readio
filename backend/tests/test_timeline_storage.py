import copy
from collections import OrderedDict

import pytest
from fastapi import HTTPException

from app.services import app_config_service, project_service, segment_status_service, timeline_service
from app.services.tts_generation_settings_service import DEFAULT_CHECKPOINT
from app.services.package_export_history_service import (
    export_location_path, read_export_history, write_export_history,
)
from app.services.timeline_storage_service import (
    decode_timeline, encode_timeline, read_timeline_file, write_timeline_file,
)
from app.utils.files import ArtifactReadError, read_json, write_json


def generated_item(uid="seg_aaaaaaaaaaaa", segment_no=1):
    return {
        "segment_uid": uid, "segment_no": segment_no,
        "speaker_key_snapshot": "narrator", "speaker_name_snapshot": "Narrator",
        "ref_audio_snapshot": "voice:narrator", "tts_text_snapshot": "Generated text",
        "duration_ms": 1000, "skip_tts_snapshot": False,
        "generation_settings_snapshot": {"checkpoint": "old-model", "num_steps": 20},
        "voice_snapshot": {"asset_fingerprint": "fingerprint", "asset_revision": 1,
                           "effective_reference_seconds": 1.0, "clip_count": 1},
    }


def test_shared_snapshot_tables_round_trip():
    first, second = generated_item(), generated_item("seg_bbbbbbbbbbbb", 2)
    skip = {"segment_uid": "seg_cccccccccccc", "segment_no": 3, "skip_tts_snapshot": True, "voice_snapshot": None}
    unresolved = {**generated_item("seg_dddddddddddd", 4), "unresolved_reason": "missing_segment_no"}
    expanded = {"items": [first, second, skip], "unresolved_items": [unresolved]}

    stored = encode_timeline(expanded)

    assert len(stored["voice_snapshots"]) == 2  # shared summary + None
    assert len(stored["generation_settings_snapshots"]) == 1
    decoded = decode_timeline(stored)
    assert decoded == expanded
    decoded["items"][0]["generation_settings_snapshot"]["num_steps"] = 999
    assert decoded["items"][1]["generation_settings_snapshot"]["num_steps"] == 20


def test_unsupported_schema_is_rejected():
    stored = encode_timeline({"items": [generated_item()]})
    stored["schema_version"] = 1
    with pytest.raises(ArtifactReadError):
        decode_timeline(stored)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    paths = project_service.ensure_project_dirs("book")
    write_json(paths.book_json, {"id": "book", "title": "Book"})
    return paths


def test_timeline_lru_reloads_evicted_replaced_and_missing_books(project, monkeypatch):
    cache = OrderedDict()
    monkeypatch.setattr(timeline_service, "_timeline_cache", cache)
    for index in range(5):
        paths = project_service.ensure_project_dirs(str(index))
        write_json(paths.book_json, {"id": str(index)})
        write_timeline_file(paths.timeline_json, {"items": [generated_item(str(index))]})
        assert str(index) in timeline_service.get_timeline_uid_index(str(index))
    first = project_service.get_book_paths("0").timeline_json
    assert len(cache) == 4 and str(first) not in cache
    assert "1" in timeline_service.get_timeline_uid_index("1")
    assert "0" in timeline_service.get_timeline_uid_index("0")
    assert str(project_service.get_book_paths("2").timeline_json) not in cache
    write_timeline_file(first, {"items": [generated_item("updated")]})
    assert "updated" in timeline_service.get_timeline_uid_index("0")
    first.unlink()
    assert timeline_service.get_timeline_uid_index("0") == {}


def test_studio_audio_reads_only_current_published_segment(project, monkeypatch):
    from app.services import library_read_service, project_snapshot_service

    item = generated_item()
    uid = item["segment_uid"]
    snapshot = {"segments": [item]}
    monkeypatch.setattr(project_snapshot_service, "require_current_project_snapshot", lambda _: snapshot)
    write_timeline_file(project.timeline_json, {"items": [item]})
    project.speaker_labels_tsv.write_text("1\tother\n")
    wav = project.audio_segments_dir / f"{uid}_narrator.wav"
    wav.touch()
    index = timeline_service.get_timeline_uid_index("book")
    assert library_read_service.get_audio_path("book", uid) == wav
    assert timeline_service.get_timeline_uid_index("book") is index
    snapshot["segments"] = []
    with pytest.raises(HTTPException) as removed:
        library_read_service.get_audio_path("book", uid)
    assert removed.value.status_code == 404
    snapshot["segments"] = [item]
    wav.unlink()
    with pytest.raises(HTTPException) as missing:
        library_read_service.get_audio_path("book", uid)
    assert missing.value.status_code == 404


def test_merge_replaces_by_uid_and_keeps_other_entries(project):
    old, second = generated_item(), generated_item("seg_bbbbbbbbbbbb", 2)
    write_timeline_file(project.timeline_json, {"items": [second, old]})

    payload = timeline_service.merge_timeline_entries(
        timeline_service.get_timeline("book"),
        [{**copy.deepcopy(old), "generation_settings_snapshot": {"checkpoint": "new-model"}}],
    )
    write_timeline_file(project.timeline_json, payload)

    items = read_timeline_file(project.timeline_json)["items"]
    assert [item["segment_no"] for item in items] == [1, 2]
    assert items[0]["generation_settings_snapshot"] == {"checkpoint": "new-model"}
    assert items[1]["generation_settings_snapshot"] == second["generation_settings_snapshot"]
    assert len(read_json(project.timeline_json)["generation_settings_snapshots"]) == 2


def test_export_locator_is_local_and_bound_to_its_version(project):
    write_export_history(project, {"version": 4, "chapter_uids": ["c1"], "sources": {}}, "D:/exports/book-v4.abk")

    assert "archive" not in read_json(project.metadata_dir / "package_exports.json")
    assert read_export_history(project)["archive"] == "D:/exports/book-v4.abk"
    write_json(export_location_path(project), {"version": 3, "archive": "D:/exports/book-v3.abk"})
    assert "archive" not in read_export_history(project)

def test_retired_model_audio_survives_settings_reload(project, tmp_path, monkeypatch):
    config_path = tmp_path / "app_config.json"
    monkeypatch.setattr(app_config_service, "APP_CONFIG_PATH", config_path)
    item = generated_item()
    uid = item["segment_uid"]
    retired = item["generation_settings_snapshot"]["checkpoint"]
    write_json(config_path, {"schema_version": 2, "app_settings": {"tts": {
        "checkpoint": retired, "modelSteps": {retired: 12}, "numSteps": 12,
        "precisionMode": "auto", "cfgGuidanceMode": "joint", "seedBase": 73,
    }}})
    write_timeline_file(project.timeline_json, {"items": [item]})
    wav = project.audio_segments_dir / f"{uid}_narrator.wav"
    wav.write_bytes(b"existing audio")
    archive = tmp_path / "book.abk"
    archive.write_bytes(b"existing package")
    write_export_history(project, {"version": 1, "chapter_uids": ["c1"]}, str(archive))
    before = {p: p.read_bytes() for p in (config_path, project.timeline_json, wav, archive)}
    for _ in range(2):
        settings = app_config_service.get_app_config()["app_settings"]["tts"]
        assert (settings["checkpoint"], settings["numSteps"], settings["precisionMode"]) == (DEFAULT_CHECKPOINT, 4, "bf16")
        assert settings["cfgGuidanceMode"] == "independent" and settings["modelSteps"] == {}
        assert settings["seedBase"] == 73
        saved = timeline_service.get_timeline_uid_index("book")[uid]
        assert segment_status_service.resolve_segment_audio_state(
            project.audio_segments_dir, segment_uid=uid, speaker_key="narrator", timeline_item=saved,
        ) == (True, str(wav))
        state = dict(timeline_item=saved, speaker_key="narrator", ref_audio="voice:narrator",
                     voice_asset_fingerprint="fingerprint", tts_text="Generated text", skip_tts=False,
                     generation_settings={"checkpoint": DEFAULT_CHECKPOINT})
        assert segment_status_service.compute_regen_state(**state, has_segment_audio=True) == (False, False)
        assert not any(segment_status_service.compute_change_reasons(**state).values())
        assert segment_status_service.compute_regen_state(**state, has_segment_audio=False) == (False, True)
        for field in ("tts_text", "voice_asset_fingerprint", "speaker_key"):
            assert segment_status_service.compute_regen_state(**{**state, field: "changed"}, has_segment_audio=True) == (True, True)
        assert read_export_history(project)["archive"] == str(archive)
        timeline_service._timeline_cache.clear()
    assert {p: p.read_bytes() for p in before} == before
