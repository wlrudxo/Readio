from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

from app.services import reference_voice_service as service


def _write_wav(path: Path, *, seconds: float, sample_rate: int = 8000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = round(seconds * sample_rate)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\0\0" * frame_count)


@pytest.fixture()
def voice_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "voices"
    monkeypatch.setattr(service, "VOICE_LIBRARY_DIR", root)
    monkeypatch.setattr(service, "VOICE_LIBRARY_PATH", root / "voice_library.json")
    monkeypatch.setattr(service, "PROJECTS_DIR", tmp_path / "projects")
    return root


def test_imports_multiple_clips_under_one_stable_voice_key(voice_store: Path, tmp_path: Path) -> None:
    first = tmp_path / "source" / "b.wav"
    second = tmp_path / "source" / "a.wav"
    _write_wav(first, seconds=2.0)
    _write_wav(second, seconds=3.0)

    result = service.import_reference_voice_files(
        file_paths=[str(first), str(second)],
        voice_key="Kei",
        display_name="Kei",
    )

    item = result["item"]
    assert item["voice_key"] == "kei"
    assert item["ref_audio"] == "voice:kei"
    assert item["clip_count"] == 2
    assert item["active_clip_count"] == 2
    assert item["total_duration_sec"] == 5.0
    assert item["readiness"] == "ready_short"
    assert all((voice_store / clip["path"]).is_file() for clip in item["clips"])

    resolved = service.resolve_reference_voice_asset("voice:kei")
    assert resolved["voice_key"] == "kei"
    assert len(resolved["ref_wavs"]) == 2
    assert resolved["raw_reference_seconds"] == 5.0


def test_duplicate_content_is_skipped_even_with_different_filename(voice_store: Path, tmp_path: Path) -> None:
    first = tmp_path / "one.wav"
    duplicate = tmp_path / "two.wav"
    _write_wav(first, seconds=1.0)
    duplicate.write_bytes(first.read_bytes())

    result = service.import_reference_voice_files(
        file_paths=[str(first), str(duplicate)],
        voice_key="voice-a",
    )

    assert result["item"]["clip_count"] == 1
    assert result["skipped"][0]["reason"] == "duplicate_content"


def test_replace_clips_preserves_existing_voice_metadata(voice_store: Path, tmp_path: Path) -> None:
    original = tmp_path / "original.wav"
    replacement = tmp_path / "replacement.wav"
    _write_wav(original, seconds=1.0)
    _write_wav(replacement, seconds=2.0)
    created = service.import_reference_voice_files(
        file_paths=[str(original)],
        voice_key="voice-a",
        display_name="Existing Voice",
        notes="keep this note",
        work="Blue Archive",
        gender="female",
        tags=["calm"],
    )["item"]
    old_path = voice_store / created["clips"][0]["path"]

    replaced = service.import_reference_voice_files(
        file_paths=[str(replacement)],
        voice_key="voice-a",
        replace=True,
    )["item"]

    assert replaced["voice_key"] == "voice-a"
    assert replaced["display_name"] == "Existing Voice"
    assert replaced["notes"] == "keep this note"
    assert replaced["work"] == "Blue Archive"
    assert replaced["gender"] == "female"
    assert replaced["tags"] == ["calm"]
    assert replaced["created_at"] == created["created_at"]
    assert replaced["clip_count"] == 1
    assert replaced["clips"][0]["original_filename"] == "replacement.wav"
    assert not old_path.exists()


def test_reorder_and_enable_change_fingerprint_but_metadata_does_not(
    voice_store: Path,
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    _write_wav(first, seconds=1.0)
    _write_wav(second, seconds=1.5)
    created = service.import_reference_voice_files(
        file_paths=[str(first), str(second)],
        voice_key="voice-a",
    )["item"]
    original_fingerprint = created["asset_fingerprint"]
    clip_uids = [clip["clip_uid"] for clip in created["clips"]]

    metadata_updated = service.update_reference_voice(
        "voice-a",
        {
            "display_name": "Changed",
            "notes": "metadata only",
            "work": "원신",
            "gender": "male",
            "tags": ["tag", "남성", "원신"],
        },
    )["item"]
    assert metadata_updated["asset_fingerprint"] == original_fingerprint
    assert metadata_updated["work"] == "원신"
    assert metadata_updated["gender"] == "male"
    assert metadata_updated["tags"] == ["tag"]

    reordered = service.reorder_reference_voice_clips("voice-a", list(reversed(clip_uids)))["item"]
    assert reordered["asset_fingerprint"] != original_fingerprint

    disabled = service.update_reference_voice_clip(
        "voice-a",
        clip_uids[0],
        {"enabled": False},
    )["item"]
    assert disabled["asset_fingerprint"] != reordered["asset_fingerprint"]


def test_resolver_does_not_rehash_managed_content(
    voice_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.wav"
    _write_wav(source, seconds=1.0)
    item = service.import_reference_voice_files(file_paths=[str(source)], voice_key="voice-a")["item"]
    managed = voice_store / item["clips"][0]["path"]
    managed.write_bytes(managed.read_bytes() + b"changed")
    stored_hash = item["clips"][0]["content_sha256"]
    monkeypatch.setattr(
        service,
        "_sha256_file",
        lambda _path: pytest.fail("runtime voice resolution must not hash managed clip content"),
    )

    resolved = service.resolve_reference_voice_asset("voice:voice-a")

    assert resolved["reference_clips"][0]["content_sha256"] == stored_hash


def test_schema_v2_is_not_migrated_at_runtime(voice_store: Path) -> None:
    voice_store.mkdir(parents=True, exist_ok=True)
    service.VOICE_LIBRARY_PATH.write_text(
        json.dumps({"schema_version": 2, "items": []}),
        encoding="utf-8",
    )

    with pytest.raises(Exception, match="Unsupported voice library schema: 2"):
        service.list_voice_library_items()

    manifest = json.loads(service.VOICE_LIBRARY_PATH.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 2
    assert not list(voice_store.glob("voice_library.v2*.json"))


def test_voice_asset_delete_is_blocked_while_project_cast_uses_key(voice_store: Path, tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    _write_wav(source, seconds=1.0)
    service.import_reference_voice_files(file_paths=[str(source)], voice_key="voice-a")
    cast_path = service.PROJECTS_DIR / "book-a" / "metadata" / "character_cast.json"
    cast_path.parent.mkdir(parents=True, exist_ok=True)
    cast_path.write_text(
        json.dumps({"items": [{"speaker_key": "narrator", "name": "Narrator", "ref_audio": "voice:voice-a"}]}),
        encoding="utf-8",
    )

    usage_payload = service.list_reference_voice_usages("voice-a")
    assert usage_payload == {
        "voice_key": "voice-a",
        "ref_audio": "voice:voice-a",
        "items": [{"book_id": "book-a", "speaker_key": "narrator", "name": "Narrator"}],
    }

    with pytest.raises(Exception, match="assigned to 1 project") as exc_info:
        service.delete_reference_voice("voice-a")

    assert exc_info.value.detail["code"] == "voice_asset_in_use"
    assert exc_info.value.detail["usages"] == usage_payload["items"]
    assert service.get_voice_library_item("voice-a")["voice_key"] == "voice-a"


def test_voice_asset_delete_can_detach_casts_without_touching_generated_artifacts(
    voice_store: Path,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.wav"
    _write_wav(source, seconds=1.0)
    created = service.import_reference_voice_files(file_paths=[str(source)], voice_key="voice-a")["item"]
    managed_clip_path = voice_store / created["clips"][0]["path"]

    project_dir = service.PROJECTS_DIR / "finished-book"
    cast_path = project_dir / "metadata" / "character_cast.json"
    cast_path.parent.mkdir(parents=True, exist_ok=True)
    cast_path.write_text(
        json.dumps(
            {
                "book_title": "Finished Book",
                "items": [
                    {"speaker_key": "hero", "name": "Hero", "ref_audio": "voice:voice-a"},
                    {"speaker_key": "narrator", "name": "Narrator", "ref_audio": "voice:other"},
                ],
            }
        ),
        encoding="utf-8",
    )
    timeline_path = project_dir / "audio" / "timeline.json"
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    timeline_payload = {
        "items": [
            {
                "segment_uid": "seg-1",
                "speaker_key_snapshot": "hero",
                "ref_audio_snapshot": "voice:voice-a",
            }
        ]
    }
    timeline_path.write_text(json.dumps(timeline_payload), encoding="utf-8")
    segment_audio_path = project_dir / "audio" / "segments" / "seg-1.wav"
    _write_wav(segment_audio_path, seconds=0.25)
    segment_audio_before = segment_audio_path.read_bytes()

    result = service.delete_reference_voice("voice-a", detach_project_casts=True)

    cast = json.loads(cast_path.read_text(encoding="utf-8"))
    assert cast["book_title"] == "Finished Book"
    assert cast["items"] == [
        {"speaker_key": "hero", "name": "Hero", "ref_audio": None},
        {"speaker_key": "narrator", "name": "Narrator", "ref_audio": "voice:other"},
    ]
    assert json.loads(timeline_path.read_text(encoding="utf-8")) == timeline_payload
    assert segment_audio_path.read_bytes() == segment_audio_before
    assert not managed_clip_path.exists()
    assert result["items"] == []
    assert result["detached_usages"] == [
        {"book_id": "finished-book", "speaker_key": "hero", "name": "Hero"}
    ]


def test_unused_voice_asset_delete_does_not_require_detach_flag(voice_store: Path, tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    _write_wav(source, seconds=1.0)
    service.import_reference_voice_files(file_paths=[str(source)], voice_key="unused-voice")

    result = service.delete_reference_voice("unused-voice")

    assert result == {"items": [], "detached_usages": []}
    assert json.loads(service.VOICE_LIBRARY_PATH.read_text(encoding="utf-8"))["items"] == []
