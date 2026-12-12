import os
from collections import OrderedDict
from types import SimpleNamespace

import pytest

from app.services import library_progress_service as progress
from app.services import listening_library_service as listening
from app.services.segment_identity_service import build_segment_audio_filename
from app.utils.files import write_json
from app.utils.jsonl import write_jsonl
from app.services.timeline_storage_service import write_timeline_file


@pytest.fixture
def project(tmp_path, monkeypatch):
    paths = SimpleNamespace(project_dir=tmp_path, segments_jsonl=tmp_path / "segments.jsonl",
                            timeline_json=tmp_path / "timeline.json", audio_segments_dir=tmp_path / "audio",
                            runtime_cache_dir=tmp_path / "cache")
    paths.audio_segments_dir.mkdir()
    monkeypatch.setattr(progress, "get_book_paths", lambda _: paths)
    monkeypatch.setattr(listening, "DATABASE_PATH", tmp_path / "state.sqlite3")
    segments = [{"segment_uid": f"uid-{i}", "segment_no": number, "text_kind": "body"}
                for i, number in enumerate([10, 30, 80, 110])]
    segments.insert(1, {"segment_uid": "scene-break", "segment_no": 20, "text_kind": "scene_break"})
    timeline = {"items": [{"segment_uid": f"uid-{i}", "segment_no": i + 1,
                           "speaker_key_snapshot": "narrator", "duration_ms": 2000} for i in [0, 2, 3]]}
    timeline["items"].append({"segment_uid": "removed", "speaker_key_snapshot": "narrator", "duration_ms": 1000})
    write_jsonl(paths.segments_jsonl, segments)
    write_timeline_file(paths.timeline_json, timeline)
    for item in timeline["items"]:
        (paths.audio_segments_dir / build_segment_audio_filename(item["segment_uid"], "narrator")).write_bytes(b"wav")
    return paths, segments, timeline


def save_position(uid, seconds=1):
    listening.put_record("book", "playback", "position", {"segment_uid": uid, "offset_ms": seconds * 1000})


def test_disjoint_audio_and_uid_position_share_current_spoken_segment_axis(project):
    save_position("uid-2")
    actual = progress.get_studio_progress("book")
    assert actual["segment_count"] == 4
    assert actual["generated_count"] == actual["local_count"] == 3
    assert actual["generated_ranges"] == [{"start": 0, "end": 1}, {"start": 2, "end": 4}]
    assert actual["position_status"] == "resolved"
    assert actual["position_percent"] == 62.5
    assert actual["position_segment_no"] == 80  # current UID mapping, never saved/timeline numbering


def test_position_changes_are_not_cached_with_unchanged_artifacts(project, monkeypatch):
    actual_read = progress.read_jsonl
    calls = []
    monkeypatch.setattr(progress, "read_jsonl", lambda path: calls.append(path) or actual_read(path))
    assert progress.get_studio_progress("book")["position_status"] == "none"
    save_position("uid-0", 0)
    assert progress.get_studio_progress("book")["position_percent"] == 0
    save_position("uid-3", 2)
    assert progress.get_studio_progress("book")["position_percent"] == 100
    assert len(calls) == 1


def test_restart_reuses_sidecar_and_rescans_only_for_a_moved_position(project, monkeypatch):
    save_position("uid-2")
    expected = progress.get_studio_progress("book")
    actual_read = progress.read_jsonl
    calls = []
    monkeypatch.setattr(progress, "read_jsonl", lambda path: calls.append(path) or actual_read(path))
    monkeypatch.setattr(progress, "_cache", OrderedDict())  # a fresh backend process
    assert progress.get_studio_progress("book") == expected
    assert calls == []
    monkeypatch.setattr(progress, "_cache", OrderedDict())
    save_position("uid-3", 2)
    assert progress.get_studio_progress("book")["position_percent"] == 100
    assert len(calls) == 1


def test_reordered_segments_move_coverage_and_saved_uid_together(project):
    paths, segments, _ = project
    save_position("uid-2")
    progress.get_studio_progress("book")
    segments[3]["segment_no"] = 5  # uid-2 becomes the first spoken segment
    write_jsonl(paths.segments_jsonl, segments)
    actual = progress.get_studio_progress("book")
    assert actual["generated_ranges"] == [{"start": 0, "end": 2}, {"start": 3, "end": 4}]
    assert actual["position_percent"] == 12.5
    assert actual["position_segment_no"] == 5


def test_wav_missing_on_this_pc_stays_generated_but_not_local(project):
    """Audio made on the production PC is in the shared timeline; only its WAV is PC-local."""
    paths, _, _ = project
    before = {path: path.read_bytes() for path in (paths.segments_jsonl, paths.timeline_json)}
    progress.get_studio_progress("book")
    old = paths.audio_segments_dir.stat()
    (paths.audio_segments_dir / build_segment_audio_filename("uid-2", "narrator")).unlink()
    os.utime(paths.audio_segments_dir, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000_000_000))
    actual = progress.get_studio_progress("book")
    assert actual["generated_count"] == 3
    assert actual["generated_ranges"] == [{"start": 0, "end": 1}, {"start": 2, "end": 4}]
    assert actual["local_count"] == 2
    assert actual["local_ranges"] == [{"start": 0, "end": 1}, {"start": 3, "end": 4}]
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize("uid", ["unknown", "uid-1"])
def test_missing_identity_or_duration_is_explicit_and_never_guessed(project, uid):
    save_position(uid)
    actual = progress.get_studio_progress("book")
    assert actual["position_status"] == "unresolved"
    assert actual["position_percent"] is None
    assert actual["position_segment_no"] is None
    assert uid in actual["position_message"]


def test_unprepared_project_has_no_coverage_or_position(project):
    paths, _, _ = project
    paths.segments_jsonl.unlink()
    paths.timeline_json.unlink()
    actual = progress.get_studio_progress("book")
    assert actual["segment_count"] == actual["generated_count"] == 0
    assert actual["generated_ranges"] == []
    assert actual["position_status"] == "none"
