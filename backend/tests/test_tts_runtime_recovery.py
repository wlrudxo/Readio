import os
from types import SimpleNamespace

import pytest

from app.services import tts_run_service as lifecycle
from app.services import tts_runtime_service as runtime
from app.services.tts_run_service import create_tts_manifest, get_tts_manifest, update_tts_manifest


@pytest.fixture
def run(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    directory = tmp_path / "tts_jobs" / "run"
    directory.mkdir(parents=True)
    wav = directory / "one.wav"
    wav.write_bytes(b"recoverable output")
    create_tts_manifest(cache_dir=cache, run_dir=directory, book_id="book", job_id="job",
                        selected=[{"segment_no": 1}], generation_settings={},
                        requested_worker_count=1, input_project_revision=1, input_fingerprint="input")
    monkeypatch.setattr(runtime, "LOCAL_TTS_WORK_DIR", directory.parent)
    monkeypatch.setattr(lifecycle, "get_book_paths", lambda _: SimpleNamespace(runtime_cache_dir=cache))
    monkeypatch.setattr(lifecycle.TTS_JOB_REGISTRY, "finish", lambda _: None)
    return cache, directory, wav


def test_another_backend_start_preserves_active_cli_job(run):
    cache, directory, wav = run
    assert runtime._process_is_alive(os.getpid())
    update_tts_manifest(cache_dir=cache, job_id="job", status="running")
    runtime.reconcile_interrupted_tts_jobs()
    assert get_tts_manifest(cache_dir=cache, job_id="job")["status"] == "running"
    assert wav.read_bytes() == b"recoverable output"


@pytest.mark.parametrize("status", ["failed", "running", "completed", "cancelled"])
def test_only_successfully_published_runs_remove_temporary_outputs(run, status):
    cache, directory, wav = run
    update_tts_manifest(cache_dir=cache, job_id="job", status=status)
    lifecycle.finish_tts_generation_run(book_id="book", job_id="job", run_dir=directory)
    published = status in {"completed", "cancelled"}
    manifest = get_tts_manifest(cache_dir=cache, job_id="job")
    assert manifest["run_dir_removed"] == published
    assert wav.exists() != published
    assert manifest["run_dir"] == (None if published else str(directory))
