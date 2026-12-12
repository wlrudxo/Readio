from __future__ import annotations

import json
import wave
from pathlib import Path

from app.services import tts_worker_payload_service as service
from app.services.tts_finalize_service import _build_generated_voice_snapshot


def _write_wav(path: Path, seconds: float) -> None:
    sample_rate = 8000
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\0\0" * round(seconds * sample_rate))


def test_external_reference_set_emits_ordered_ref_wavs_and_runtime_fingerprint(tmp_path: Path) -> None:
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    output = tmp_path / "runtime_voice_map.json"
    _write_wav(first, 1.0)
    _write_wav(second, 1.5)

    service.build_runtime_voice_map(
        raw_voice_map={"speaker": {"name": "Speaker", "ref_wavs": [str(first), str(second)]}},
        output_path=output,
        checkpoint="Aratako/Irodori-TTS-v5-Small",
        codec_precision="bf16",
        max_ref_seconds=120.0,
        ref_normalize_db=-16.0,
    )

    item = json.loads(output.read_text(encoding="utf-8"))["speaker"]
    assert item["ref_wavs"] == [str(first.resolve()), str(second.resolve())]
    assert len(item["reference_clips"]) == 2
    assert len(item["asset_fingerprint"]) == 64
    assert len(item["runtime_fingerprint"]) == 64
    assert "ref_wav" not in item


def test_runtime_fingerprint_changes_with_model_reference_order_and_preprocessing(tmp_path: Path, second_checkpoint) -> None:
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    _write_wav(first, 1.0)
    _write_wav(second, 1.5)

    def fingerprint(paths: list[Path], *, seconds: float = 120.0, normalize_db: float = -16.0, checkpoint: str = "Aratako/Irodori-TTS-v5-Small") -> str:
        output = tmp_path / f"voice-map-{len(list(tmp_path.glob('voice-map-*.json')))}.json"
        service.build_runtime_voice_map(
            raw_voice_map={"speaker": {"ref_wavs": [str(path) for path in paths]}},
            output_path=output,
            checkpoint=checkpoint,
            codec_precision="bf16",
            max_ref_seconds=seconds,
            ref_normalize_db=normalize_db,
        )
        return json.loads(output.read_text(encoding="utf-8"))["speaker"]["runtime_fingerprint"]

    original = fingerprint([first, second])
    assert fingerprint([first, second], checkpoint=second_checkpoint) != original
    assert fingerprint([second, first]) != original
    assert fingerprint([first, second], seconds=60.0) != original
    assert fingerprint([first, second], normalize_db=-20.0) != original


def test_voice_snapshot_keeps_summary_and_reference_change_identity() -> None:
    snapshot = _build_generated_voice_snapshot(
        {
            "speaker": {
                "name": "Speaker",
                "ref_audio": "voice:speaker",
                "voice_key": "speaker",
                "asset_revision": 3,
                "asset_fingerprint": "asset-hash",
                "runtime_fingerprint": "runtime-hash",
                "reference_clips": [
                    {"clip_uid": "one", "content_sha256": "hash-one", "duration_ms": 80_000},
                    {"clip_uid": "two", "content_sha256": "hash-two", "duration_ms": 50_000},
                ],
            }
        },
        "speaker",
        {"max_ref_seconds": 120.0},
    )

    assert snapshot is not None
    assert snapshot["asset_fingerprint"] == "asset-hash"
    assert snapshot == {
        "asset_fingerprint": "asset-hash",
        "asset_revision": 3,
        "effective_reference_seconds": 120.0,
        "clip_count": 2,
    }
