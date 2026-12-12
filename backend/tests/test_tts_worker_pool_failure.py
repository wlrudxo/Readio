import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import tts_runtime_service as runtime


class FailingWorker:
    def __init__(self) -> None:
        self.batches = 0

    def configure(self, payload: dict) -> dict:
        return {}

    def synthesize_batch(self, payload: dict) -> dict:
        self.batches += 1
        raise HTTPException(status_code=500, detail={
            "message": "TTS worker synthesize_batch failed (OutOfMemoryError): CUDA out of memory.",
            "error_type": "OutOfMemoryError", "error": "CUDA out of memory.",
        })


def test_failed_batch_stops_queued_batches(tmp_path: Path, monkeypatch, second_checkpoint) -> None:
    worker = FailingWorker()
    manager = runtime.IrodoriWorkerPoolManager()
    monkeypatch.setattr(manager, "ensure_minimum_pool", lambda count: [worker])
    voice_map = tmp_path / "voice_map.json"
    voice_map.write_text(json.dumps({"narrator": {"ref_wavs": [], "reference_clips": [], "runtime_fingerprint": "f"}}))
    # Five items leave queued batches after the first batch fails.
    items = [{"segment_no": n, "speaker": "narrator", "tts_text": "あ" * n} for n in range(1, 6)]
    events = manager.iter_synthesize_segments(
        worker_count=1,
        base_payload={"checkpoint": second_checkpoint, "voice_map": str(voice_map),
                      "output_dir": str(tmp_path), "reference_cache_dir": str(tmp_path), "seed_base": 1},
        items=items,
        cancel_flag_path=tmp_path / "cancel.requested",
    )

    with pytest.raises(HTTPException) as failed:
        list(events)
    assert failed.value.detail["batch_no"] == 1
    assert failed.value.detail["error_type"] == "OutOfMemoryError"
    assert "배치 크기" in failed.value.detail["message"]
    assert worker.batches == 1
