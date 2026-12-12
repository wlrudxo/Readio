from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import json
import shutil
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import tts_run_service as runs
from app.services import tts_runtime_service as runtime
from app.services import tts_service as synthesis


def test_cancel_cannot_recreate_finished_run(tmp_path, monkeypatch):
    registry = runs.TtsJobRegistry()
    job = registry.create("book")
    run_dir = tmp_path / "tts_jobs" / "run"
    run_dir.mkdir(parents=True)
    flag = run_dir / "cancel.requested"
    registry.attach_cancel_flag(job.job_id, flag)
    writing = threading.Event()
    resume = threading.Event()
    finishing = threading.Event()
    finished = threading.Event()
    original_mkdir = Path.mkdir

    def paused_mkdir(path, *args, **kwargs):
        if path == run_dir:
            writing.set()
            assert resume.wait(5)
        return original_mkdir(path, *args, **kwargs)

    def finish():
        finishing.set()
        registry.finish(job.job_id)
        shutil.rmtree(run_dir)
        finished.set()

    monkeypatch.setattr(Path, "mkdir", paused_mkdir)
    with ThreadPoolExecutor(max_workers=2) as executor:
        cancellation = executor.submit(registry.request_cancel, book_id="book", job_id=job.job_id)
        try:
            assert writing.wait(5)
            cleanup = executor.submit(finish)
            assert finishing.wait(5)
            # The old implementation finishes while cancellation is paused before mkdir.
            finished.wait(0.5)
        finally:
            resume.set()
        assert cancellation.result(timeout=5)["cancel_requested"]
        cleanup.result(timeout=5)

    assert not run_dir.exists(), "late cancellation recreated a finished run"
    with pytest.raises(HTTPException) as error:
        registry.request_cancel(book_id="book", job_id=job.job_id)
    assert error.value.status_code == 404


@pytest.fixture
def generation(tmp_path, monkeypatch):
    registry = runs.TtsJobRegistry()
    lock = threading.Lock()
    paths = SimpleNamespace(runtime_cache_dir=tmp_path / "cache")
    monkeypatch.setattr(runs, "TTS_JOB_REGISTRY", registry)
    monkeypatch.setattr(synthesis, "TTS_JOB_REGISTRY", registry)
    monkeypatch.setattr(runs, "TTS_GENERATION_LOCK", lock)
    monkeypatch.setattr(runs, "get_book_paths", lambda book_id: paths)
    monkeypatch.setattr(runtime, "LOCAL_TTS_WORK_DIR", tmp_path / "tts_jobs")
    monkeypatch.setattr(synthesis, "acquire_project_operation", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(synthesis, "load_book", lambda book_id: None)
    monkeypatch.setattr(synthesis, "read_project_revision", lambda book_id: 1)
    monkeypatch.setattr(synthesis, "resolve_tts_rules", lambda book_id: ({"items": []}, {"items": [], "ruby": {}}))
    selected = [{"segment_no": n, "segment_uid": f"seg-{n}", "speaker": "narrator",
                 "text": f"synthetic {n}", "tts_text": f"synthetic {n}", "skip_tts": False}
                for n in (1, 2)]
    monkeypatch.setattr(synthesis, "select_generation_items", lambda *a, **kw: selected)
    monkeypatch.setattr(synthesis, "_build_raw_voice_map", lambda *a, **kw: {"narrator": {}})
    monkeypatch.setattr(synthesis, "build_synthesis_worker_payload", lambda **kw: ({}, "bf16"))
    published = tmp_path / "published"
    published.mkdir()
    old_audio = published / "seg-2.wav"
    old_audio.write_bytes(b"previous audio")
    closed = []

    def worker(**kwargs):
        try:
            kwargs["on_segment_complete"]({"segment_no": 1, "output_wav": str(tmp_path / "one.wav")})
            yield {"type": "progress", "current": 1, "total": 2, "segment_no": 1}
            return {"completed_segment_nos": [1], "cancelled": True}
        finally:
            closed.append(True)

    def publish(**kwargs):
        segment_nos = [item["segment_no"] for item in kwargs["checkpoint_selected"]]
        audio = published / "seg-1.wav"
        audio.write_bytes(b"checkpoint audio")
        runs.record_tts_generation_checkpoint(paths=paths, job_id=kwargs["job_id"],
                                             segment_nos=segment_nos, published_segments=[str(audio)])
        return {"published_segments": [str(audio)]}

    monkeypatch.setattr(synthesis, "iter_tts_worker_events", worker)
    monkeypatch.setattr(synthesis, "_publish_tts_generation_checkpoint_if_current", publish)
    return SimpleNamespace(registry=registry, lock=lock, paths=paths, closed=closed,
                           old_audio=old_audio, worker=worker, published=published)


def manifest_for(generation, job_id):
    return runs.read_tts_manifest(cache_dir=generation.paths.runtime_cache_dir, job_id=job_id)


def assert_next_run_succeeds(generation):
    events = list(synthesis._generate_synthesis_events("book"))
    job_id = events[0]["job_id"]
    assert events[-1]["type"] == "complete"
    assert events[-1]["result"]["status"] == "cancelled"
    manifest = manifest_for(generation, job_id)
    assert manifest["status"] == "cancelled"
    assert manifest["checkpointed_segment_nos"] == [1]
    assert manifest["run_dir_removed"]
    assert generation.old_audio.read_bytes() == b"previous audio"
    assert (generation.published / "seg-1.wav").read_bytes() == b"checkpoint audio"
    assert not generation.lock.locked()
    return job_id


@pytest.mark.parametrize("failure", ["cancel_flag", "worker_close", "manifest_finish"])
def test_cleanup_failure_releases_job_and_allows_next_run(generation, monkeypatch, failure):
    events = synthesis._generate_synthesis_events("book")
    job_id = next(events)["job_id"]
    assert next(events)["type"] == "progress"
    assert manifest_for(generation, job_id)["status"] == "running"

    def fail(*args, **kwargs):
        raise OSError(f"injected {failure}")

    with monkeypatch.context() as patch:
        if failure == "cancel_flag":
            patch.setattr(Path, "touch", fail)
        elif failure == "worker_close":
            # Closing an actual generator can fail while releasing its resources.
            def failing_worker(**kwargs):
                try:
                    yield from generation.worker(**kwargs)
                finally:
                    fail()
            events.close()
            patch.setattr(synthesis, "iter_tts_worker_events", failing_worker)
            events = synthesis._generate_synthesis_events("book")
            job_id = next(events)["job_id"]
            next(events)
        else:
            patch.setattr(runs, "update_tts_manifest", fail)
        with pytest.raises(OSError, match=f"injected {failure}"):
            events.close()

    assert generation.closed, "worker iterator was left open"
    assert not generation.lock.locked(), "cleanup failure leaked the global generation slot"
    with pytest.raises(HTTPException) as error:
        generation.registry.request_cancel(book_id="book", job_id=job_id)
    assert error.value.status_code == 404
    manifest = manifest_for(generation, job_id)
    assert manifest["status"] == ("running" if failure == "manifest_finish" else "interrupted")
    assert Path(manifest["run_dir"]).exists()
    assert generation.old_audio.read_bytes() == b"previous audio"
    assert assert_next_run_succeeds(generation) != job_id


def test_worker_failure_records_error_and_next_run_has_fresh_progress(generation, monkeypatch):
    def failed_worker(**kwargs):
        yield {"type": "progress", "current": 0, "total": 2}
        raise RuntimeError("injected synthesis failure")

    with monkeypatch.context() as patch:
        patch.setattr(synthesis, "iter_tts_worker_events", failed_worker)
        events = synthesis._generate_synthesis_events("book")
        job_id = next(events)["job_id"]
        with pytest.raises(RuntimeError, match="injected synthesis failure"):
            list(events)
    manifest = manifest_for(generation, job_id)
    assert manifest["status"] == "failed"
    assert manifest["error"]["message"] == "injected synthesis failure"
    assert manifest["checkpointed_segment_nos"] == []
    assert Path(manifest["run_dir"]).exists()
    assert assert_next_run_succeeds(generation) != job_id


def test_rejected_job_does_not_release_active_job_slot(generation):
    active = synthesis._generate_synthesis_events("book")
    job_id = next(active)["job_id"]
    next(active)
    rejected = synthesis._generate_synthesis_events("book")
    try:
        with pytest.raises(HTTPException) as error:
            list(rejected)
        assert error.value.status_code == 409
        assert generation.lock.locked()
        assert list(generation.registry._jobs) == [job_id]
        assert generation.registry.request_cancel(book_id="book", job_id=job_id)["cancel_requested"]
        assert list(active)[-1]["result"]["status"] == "cancelled"
    finally:
        active.close()
    assert_next_run_succeeds(generation)


def test_cancel_is_available_at_job_and_closed_before_last_flush(generation):
    events = synthesis._generate_synthesis_events("book")
    job_id = next(events)["job_id"]
    assert generation.registry.request_cancel(book_id="book", job_id=job_id)["cancel_requested"]
    assert next(events)["type"] == "progress"
    assert next(events)["phase"] == "cancel_checkpoint"
    with pytest.raises(HTTPException) as error:
        generation.registry.request_cancel(book_id="book", job_id=job_id)
    assert error.value.status_code == 404
    complete, = list(events)
    assert complete["type"] == "complete" and complete["result"]["selected_count"] == 1
    assert not generation.lock.locked()


def test_disconnect_does_not_flush_pending_audio_or_emit_completion(generation):
    stream = synthesis.stream_synthesize_selection("book")
    job_id = json.loads(next(stream))["job_id"]
    assert json.loads(next(stream))["type"] == "progress"
    stream.close()
    assert not list(stream)
    assert manifest_for(generation, job_id)["status"] == "interrupted"
    assert not (generation.published / "seg-1.wav").exists()
    assert not generation.lock.locked()


@pytest.mark.parametrize("step", ["completed", "cleanup"])
def test_history_error_after_publication_is_the_only_terminal_event(generation, monkeypatch, step):
    update = runs.update_tts_manifest

    def fail_last_write(**kwargs):
        if (step == "completed" and kwargs.get("status") == "cancelled") or (
            step == "cleanup" and kwargs.get("run_dir_removed")
        ):
            raise PermissionError("history unavailable")
        return update(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runs, "update_tts_manifest", fail_last_write)
        events = list(map(json.loads, synthesis.stream_synthesize_selection("book")))
    terminal = [e for e in events if e["type"] in {"complete", "error"}]
    assert [e["type"] for e in terminal] == ["error"]
    assert terminal[0]["code"] == "tts_history_after_publish"
    assert (generation.published / "seg-1.wav").read_bytes() == b"checkpoint audio"
    assert not generation.lock.locked()
    assert_next_run_succeeds(generation)
