from app.services.segment_status_service import resolve_segment_audio_state
from app.services.segment_identity_service import build_segment_audio_filename


def test_relabeling_previews_the_published_voice_until_regeneration(tmp_path):
    uid = "seg_0123456789ab"
    original = tmp_path / build_segment_audio_filename(uid, "original")
    replacement = tmp_path / build_segment_audio_filename(uid, "new_label")
    original.write_bytes(b"original WAV")
    replacement.write_bytes(b"old unrelated new-label attempt")
    present, path = resolve_segment_audio_state(tmp_path, segment_uid=uid, speaker_key="new_label",
        timeline_item={"speaker_key_snapshot": "original", "audio_segment_path": "C:/another-pc/wrong.wav"})
    assert present and path == str(original)
    original.unlink()
    assert resolve_segment_audio_state(tmp_path, segment_uid=uid, speaker_key="new_label",
        timeline_item={"speaker_key_snapshot": "original", "audio_segment_path": str(replacement)}) == (False, None)


def test_missing_audio_directory_is_empty(tmp_path):
    from app.services.segment_status_service import list_segment_audio_filenames
    assert list_segment_audio_filenames(tmp_path / "missing") == set()


def test_unpublished_or_skipped_wav_is_not_playable(tmp_path):
    uid = "seg_0123456789ab"
    wav = tmp_path / build_segment_audio_filename(uid, "narrator")
    wav.write_bytes(b"old audio")
    for snapshot in ({}, {"speaker_key_snapshot": "narrator", "skip_tts_snapshot": True, "duration_ms": 1200}):
        assert resolve_segment_audio_state(
            tmp_path, segment_uid=uid, speaker_key="narrator", timeline_item=snapshot, audio_filenames={wav.name},
        ) == (False, None)
    assert wav.read_bytes() == b"old audio"
