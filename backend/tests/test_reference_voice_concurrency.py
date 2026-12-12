from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading

import pytest

from app.services import reference_voice_service as service
from app.services.project_state_service import acquire_project_operation
from test_reference_voice_assets import voice_store, _write_wav


@pytest.mark.parametrize("operation", ["import", "update", "clip_update", "reorder", "clip_delete", "delete"])
def test_library_mutations_preserve_concurrent_update(voice_store, tmp_path, monkeypatch, operation):
    source = tmp_path / "one.wav"
    other = tmp_path / "two.wav"
    _write_wav(source, seconds=0.01)
    _write_wav(other, seconds=0.02)
    asset = service.import_reference_voice_files(file_paths=[str(source), str(other)], voice_key="first")["item"]
    service.import_reference_voice_files(file_paths=[str(source)], voice_key="second")
    uids = [clip["clip_uid"] for clip in asset["clips"]]
    actions = {
        "import": lambda: service.import_reference_voice_files(file_paths=[str(source)], voice_key="third"),
        "update": lambda: service.update_reference_voice("first", {"notes": "changed"}),
        "clip_update": lambda: service.update_reference_voice_clip("first", uids[0], {"transcript": "changed"}),
        "reorder": lambda: service.reorder_reference_voice_clips("first", uids[::-1]),
        "clip_delete": lambda: service.delete_reference_voice_clip("first", uids[0]),
        "delete": lambda: service.delete_reference_voice("first"),
    }
    saving = threading.Event()
    release = threading.Event()
    second_started = threading.Event()
    real_save = service._save_voice_library

    def paused_save(payload):
        if not saving.is_set():
            saving.set()
            assert release.wait(5)
        return real_save(payload)

    def second_update():
        second_started.set()
        return service.update_reference_voice("second", {"notes": "concurrent"})

    monkeypatch.setattr(service, "_save_voice_library", paused_save)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(actions[operation])
        try:
            assert saving.wait(5)
            second = pool.submit(second_update)
            assert second_started.wait(5)
            # The first writer holds the transaction, so the second cannot finish.
            assert not threading.Event().wait(0.1) and not second.done()
        finally:
            release.set()
        first.result(timeout=5)
        second.result(timeout=5)
    monkeypatch.setattr(service, "_voice_library_cache", None)
    assert service.get_voice_library_item("second")["notes"] == "concurrent"
    keys = {item["voice_key"] for item in service.list_voice_library_items()}
    assert ("first" in keys) == (operation != "delete")
    if operation == "import":
        assert "third" in keys


def test_delete_waits_for_project_without_holding_library_lock(voice_store, tmp_path, monkeypatch):
    source = tmp_path / "one.wav"
    _write_wav(source, seconds=0.01)
    service.import_reference_voice_files(file_paths=[str(source)], voice_key="first")
    project = service.PROJECTS_DIR / "locked-book"
    project.mkdir(parents=True)
    waiting = threading.Event()

    @contextmanager
    def observed_project_lock(*args, **kwargs):
        waiting.set()
        with acquire_project_operation(*args, **kwargs):
            yield

    monkeypatch.setattr(service, "acquire_project_operation", observed_project_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        with acquire_project_operation("locked-book", "test"):
            deleting = pool.submit(service.delete_reference_voice, "first")
            assert waiting.wait(5)
            updating = pool.submit(service.update_reference_voice, "first", {"notes": "before delete"})
            assert updating.result(timeout=5)["item"]["notes"] == "before delete"
        assert deleting.result(timeout=5)["items"] == []


def test_failed_save_releases_lock_and_preserves_library(voice_store, tmp_path, monkeypatch):
    source = tmp_path / "one.wav"
    _write_wav(source, seconds=0.01)
    service.import_reference_voice_files(file_paths=[str(source)], voice_key="first")
    before = service.VOICE_LIBRARY_PATH.read_bytes()
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("fixture disk failure")
        patch.setattr(service, "write_json", fail)
        with pytest.raises(OSError, match="fixture disk failure"):
            service.update_reference_voice("first", {"notes": "lost"})
    assert service.VOICE_LIBRARY_PATH.read_bytes() == before
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(service.update_reference_voice, "first", {"notes": "saved"}).result(timeout=5)
    assert result["item"]["notes"] == "saved"
