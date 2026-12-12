from pathlib import Path
import shutil
import wave

import pytest
from fastapi import HTTPException

from app.services.audio_assembly_service import build_export_manifest, write_export_wav
from app.services.audiobook_package_service import _render_opus, CHAPTER_TAIL_SILENCE_MS
from app.services.audio_probe_service import probe_audio_duration_ms
from app.services.segment_identity_service import build_segment_audio_filename


def _wav(path, rate, frames, channels=1):
    with wave.open(str(path), "wb") as output:
        output.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x00" * frames * channels)


def _items(root, count, rate=48000, frames=500):
    items = []
    for number in range(count):
        uid = f"seg_{number:012x}"
        _wav(root / build_segment_audio_filename(uid, "narrator"), rate, frames)
        items.append({"segment_no": number + 1, "segment_uid": uid, "speaker": "narrator", "text": "Synthetic sentence", "skip_tts": False})
    return items


@pytest.mark.parametrize("rate", [44100, 48000])
def test_thousand_fractional_durations_match_wav_and_srt(tmp_path, rate):
    items = _items(tmp_path, 1000, rate)
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=items,
        same_speaker_pause_ms=1, paragraph_break_pause_ms=1, speaker_change_pause_ms=1)
    expected_frames = 1000 * 500 + 999 * round(rate / 1000)
    expected_ms = round(expected_frames * 1000 / rate)
    assert manifest["items"][-1]["end_ms"] == expected_ms
    path = tmp_path / "assembled.wav"
    assert write_export_wav(path, manifest["items"]) == (rate, expected_ms)
    with wave.open(str(path)) as audio:
        assert audio.getnframes() == expected_frames
    for item in manifest["items"]:
        assert item["start_ms"] == round(item["start_frame"] * 1000 / rate)
        assert item["end_ms"] - item["start_ms"] == item["duration_ms"]
    assert manifest["srt_text"].count(" --> ") == 1000


def test_thousand_sentence_opus_passes_production_duration_guard(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/ffprobe required for real Opus encoding")
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=_items(tmp_path, 1000),
                                     same_speaker_pause_ms=0)
    target = tmp_path / "chapter.opus"
    _render_opus(target, tmp_path / "assembly.wav", manifest["items"])
    assert abs(probe_audio_duration_ms(target) - manifest["items"][-1]["end_ms"] - CHAPTER_TAIL_SILENCE_MS) <= 100


def test_leading_trailing_scene_pauses_and_speaker_gaps(tmp_path):
    items = _items(tmp_path, 2, rate=44100)
    items[1]["speaker"] = "other"
    _wav(tmp_path / build_segment_audio_filename(items[1]["segment_uid"], "other"), 44100, 500)
    pause = {"segment_no": 3, "segment_uid": "seg_ffffffffffff", "speaker": "", "text": "", "skip_tts": True, "pause_ms": 7}
    sequence = [{**pause, "segment_no": 4}, *items, pause]
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=sequence, speaker_change_pause_ms=3)
    expected_frames = 2 * round(44100 * 7 / 1000) + 1000 + round(44100 * 3 / 1000)
    output = tmp_path / "assembly.wav"
    assert write_export_wav(output, manifest["items"])[1] == round(expected_frames * 1000 / 44100)
    with wave.open(str(output)) as audio:
        assert audio.getnframes() == expected_frames


def test_changed_frame_count_fails_without_modifying_source(tmp_path):
    items = _items(tmp_path, 1)
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=items)
    source = Path(manifest["items"][0]["audio_file"])
    _wav(source, 48000, 600)
    before = source.read_bytes()
    with pytest.raises(HTTPException, match="format/frame mismatch"):
        write_export_wav(tmp_path / "assembly.wav", manifest["items"])
    assert source.read_bytes() == before


def test_mixed_sample_rates_fail_explicitly(tmp_path):
    items = _items(tmp_path, 2)
    _wav(tmp_path / build_segment_audio_filename(items[1]["segment_uid"], "narrator"), 44100, 500)
    with pytest.raises(HTTPException, match="format mismatch"):
        build_export_manifest(project_segments_dir=tmp_path, items=items)
