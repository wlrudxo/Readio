from __future__ import annotations

import json
import os
import wave
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import HTTPException

from app.services import voice_test_service as service


def _write_wav(path: Path, seconds: float = 1.0) -> None:
    sample_rate = 8000
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\0\0" * round(seconds * sample_rate))


@pytest.fixture()
def voice_test_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    source_sets = tmp_path / "voice_sources"
    runs = tmp_path / "voice_tests"
    monkeypatch.setattr(service, "VOICE_SOURCE_SETS_DIR", source_sets)
    monkeypatch.setattr(service, "VOICE_TEST_RUNS_DIR", runs)
    return source_sets, runs


def _create_source_set(source_sets: Path, *, schema_version: int = 2) -> dict[str, Any]:
    source_set_dir = source_sets / "test-pool"
    first = source_set_dir / "files" / "first.wav"
    second = source_set_dir / "files" / "second.wav"
    _write_wav(first, 1.0)
    _write_wav(second, 1.5)
    clips = [
        {"id": "first", "label": "First", "relative_path": "first.wav", "source_path": str(first), "duration_sec": 1.0},
        {"id": "second", "label": "Second", "relative_path": "second.wav", "source_path": str(second), "duration_sec": 1.5},
    ]
    manifest: dict[str, Any] = {
        "schema_version": schema_version,
        "id": "test-pool",
        "label": "Kei",
        "created_at": "2026-08-03T00:00:00+00:00",
    }
    manifest["clips" if schema_version == 2 else "candidates"] = clips
    (source_set_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_selected_clips_form_one_ordered_reference_set_per_text(
    voice_test_dirs: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_sets, _ = voice_test_dirs
    _create_source_set(source_sets)
    captured: dict[str, Any] = {}

    def fake_build_synthesis_worker_payload(**kwargs: Any) -> tuple[dict[str, Any], str]:
        captured.update(kwargs)
        return {"fake": True}, "bf16"

    def fake_worker_events(*, items: list[dict[str, Any]], **_: Any) -> Iterator[dict[str, Any]]:
        output_paths: dict[str, str] = {}
        for item in items:
            output = tmp_path / "worker" / f"{item['segment_no']}.wav"
            _write_wav(output, 0.25)
            output_paths[str(item["segment_no"])] = str(output)
        if False:
            yield {}
        return {
            "completed_segment_nos": [item["segment_no"] for item in items],
            "output_wavs_by_segment_no": output_paths,
        }

    monkeypatch.setattr(service, "build_synthesis_worker_payload", fake_build_synthesis_worker_payload)
    monkeypatch.setattr(service, "iter_tts_worker_events", fake_worker_events)
    monkeypatch.setattr(service, "acquire_tts_generation_slot", lambda blocking=False: True)
    monkeypatch.setattr(service, "release_tts_generation_slot", lambda: None)

    events = list(
        service.stream_voice_test_run(
            source_set_id="test-pool",
            clip_ids=["second", "first"],
            texts=["first text", "second text"],
            tts_settings={"max_ref_seconds": 2.0, "irodori_worker_count": 4},
        )
    )

    assert events[1] == {"type": "started", "total": 2}
    assert len(captured["selected"]) == 2
    assert {item["speaker"] for item in captured["selected"]} == {service.REFERENCE_SET_SPEAKER_KEY}
    reference_voice = captured["raw_voice_map"][service.REFERENCE_SET_SPEAKER_KEY]
    assert [Path(path).name for path in reference_voice["ref_wavs"]] == ["first.wav", "second.wav"]

    result = events[-1]["result"]
    assert result["schema_version"] == 2
    assert [clip["id"] for clip in result["selected_clips"]] == ["first", "second"]
    assert result["normalized_worker_count"] == 1
    assert result["raw_reference_seconds"] == 2.5
    assert result["effective_reference_seconds"] == 2.0
    assert len(result["results"]) == 2
    assert [item["audio_path"] for item in result["results"]] == ["text_01.wav", "text_02.wav"]
    assert all("candidate_id" not in item for item in result["results"])
    assert "candidates" not in result


def test_unknown_or_duplicate_clip_ids_fail_closed(
    voice_test_dirs: tuple[Path, Path],
) -> None:
    source_sets, _ = voice_test_dirs
    _create_source_set(source_sets)

    with pytest.raises(HTTPException, match="Unknown reference clip ids"):
        next(service.stream_voice_test_run(source_set_id="test-pool", clip_ids=["missing"], texts=["text"], tts_settings={}))
    with pytest.raises(HTTPException, match="must be unique"):
        next(service.stream_voice_test_run(source_set_id="test-pool", clip_ids=["first", "first"], texts=["text"], tts_settings={}))


def test_reorder_voice_source_clips_persists_exact_order(
    voice_test_dirs: tuple[Path, Path],
) -> None:
    source_sets, _ = voice_test_dirs
    _create_source_set(source_sets)

    reordered = service.reorder_voice_source_clips("test-pool", ["second", "first"])

    assert [clip["id"] for clip in reordered["clips"]] == ["second", "first"]
    persisted = json.loads((source_sets / "test-pool" / "manifest.json").read_text(encoding="utf-8"))
    assert [clip["id"] for clip in persisted["clips"]] == ["second", "first"]

    with pytest.raises(HTTPException, match="every clip id exactly once"):
        service.reorder_voice_source_clips("test-pool", ["first", "first"])


def test_duration_filter_removes_long_then_short_without_dropping_below_120_seconds() -> None:
    exclusions = service._duration_filter_exclusions([70.0, 60.0, 50.0, 2.0, 1.0])

    assert exclusions == {
        1: "duration_filter_long",
        4: "duration_filter_short",
        3: "duration_filter_short",
    }
    assert service._duration_filter_exclusions([70.0, 48.0, 2.0]) == {}


def test_cleanup_keeps_only_newest_voice_test_runs(tmp_path: Path) -> None:
    runs_dir = tmp_path / "voice_tests"
    run_dirs = [runs_dir / f"run-{index}" for index in range(4)]
    for index, run_dir in enumerate(run_dirs):
        run_dir.mkdir(parents=True)
        (run_dir / "sample.wav").write_bytes(b"audio")
        os.utime(run_dir, (index, index))

    result = service.cleanup_old_voice_test_runs(runs_dir, keep=2)

    assert result == {"removed": 2, "failed": 0}
    assert {path.name for path in runs_dir.iterdir()} == {"run-2", "run-3"}


def test_import_files_applies_optional_duration_filter(
    voice_test_dirs: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_sets, _ = voice_test_dirs
    durations = {
        "longest": 70.0,
        "long": 60.0,
        "normal": 50.0,
        "short": 2.0,
        "shortest": 1.0,
    }
    source_files: list[Path] = []
    for stem in durations:
        source = tmp_path / "source" / f"{stem}.wav"
        _write_wav(source, 0.1)
        source_files.append(source)

    monkeypatch.setattr(
        service,
        "_probe_audio_duration_sec",
        lambda path: durations[Path(path).stem],
    )

    manifest = service.import_voice_source_files(
        [str(path) for path in source_files],
        source_set_id="test-pool",
        filter_extreme_durations=True,
    )

    assert manifest["imported_count"] == 2
    assert manifest["filtered_count"] == 3
    assert manifest["filtered_duration_sec"] == 63.0
    assert manifest["skipped_count"] == 3
    assert [clip["label"] for clip in manifest["clips"]] == ["longest", "normal"]
    assert sorted(path.name for path in (source_sets / "test-pool" / "files").iterdir()) == [
        "longest.wav",
        "normal.wav",
    ]
