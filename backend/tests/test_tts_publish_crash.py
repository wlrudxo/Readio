"""Real process termination with synthetic WAVs; no app or worker is started."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

import test_tts_publish_transaction as fixtures


CHILD = r'''
import json, sys, time
from pathlib import Path
from unittest.mock import patch
from app.services import project_service, tts_finalize_service as service
spec = json.loads(Path(sys.argv[1]).read_text())
project_service.PROJECTS_DIR = Path(spec['projects'])
project_service.LOCAL_PROJECT_WORKSPACE_ROOT = Path(spec['workspace'])
phase = sys.argv[2]
def stop():
    Path(spec['ready']).write_text('ready')
    while True:
        time.sleep(0.05)
real_replace = service._replace_staged_file
audio_count = 0
def replace(staged, target):
    global audio_count
    real_replace(staged, target)
    if target.suffix == '.wav':
        audio_count += 1
        if phase == f'audio{audio_count}': stop()
    if phase == 'timeline' and target.name == 'timeline.json.gz': stop()
real_write = service.write_json
def write(path, data):
    real_write(path, data)
    if phase == data.get('state'): stop()
real_unlink = Path.unlink
def unlink(path, *args, **kwargs):
    real_unlink(path, *args, **kwargs)
    if phase == 'obsolete' and path.name == spec['obsolete']: stop()
real_restore = service.restore_backup_file
def restore(backup, target):
    real_restore(backup, target)
    if phase == 'recover': stop()
real_rmtree = service.shutil.rmtree
def rmtree(path, *args, **kwargs):
    if phase == 'cleanup':
        next((Path(path) / 'backup' / 'audio').glob('*.wav')).unlink()
        stop()
    return real_rmtree(path, *args, **kwargs)
with patch.object(service, '_replace_staged_file', replace), patch.object(service, 'write_json', write), patch.object(Path, 'unlink', unlink), patch.object(service, 'restore_backup_file', restore), patch.object(service.shutil, 'rmtree', rmtree):
    if phase in {'recover', 'restart'}:
        service.recover_all_tts_publish_transactions()
    else:
        service.finalize_synthesis_run('book', paths=project_service.get_book_paths('book'), selected=spec['selected'], raw_voice_map={}, generation_settings_snapshot={}, generated_outputs={int(k): Path(v) for k,v in spec['outputs'].items()})
'''


def _run_child(spec, phase, *, kill=False):
    ready = Path(json.loads(spec.read_text())["ready"])
    ready.unlink(missing_ok=True)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    child = subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(spec), phase], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        if kill:
            deadline = time.monotonic() + 15
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert ready.exists(), child.communicate(timeout=1)
            child.kill()
        stdout, stderr = child.communicate(timeout=15)
        if not kill:
            assert child.returncode == 0, (stdout, stderr)
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()


@pytest.mark.parametrize("phase", ["prepared", "audio1", "audio2", "obsolete", "timeline", "committed", "cleanup"])
@pytest.mark.parametrize("existing", [True, False])
def test_restart_recovers_each_publish_boundary(phase, existing):
    fixture = fixtures.TtsPublishTransactionTests()
    fixture.setUp()
    try:
        if not existing:
            for path in fixture.final_paths:
                path.unlink()
            fixture.paths.timeline_json.unlink()
        before_audio = {p.name: p.read_bytes() for p in fixture.paths.audio_segments_dir.glob("*.wav")}
        before_timeline = fixture.paths.timeline_json.read_bytes() if existing else None
        spec = Path(fixture.temp_dir.name) / "child.json"
        spec.write_text(json.dumps({
            "projects": str(fixture.paths.project_dir.parent),
            "workspace": str(fixture.paths.workspace_dir.parent),
            "ready": str(spec.with_suffix(".ready")),
            "obsolete": fixture.old_variant.name,
            "selected": fixture.selected,
            "outputs": {k: str(v) for k, v in fixture.generated_outputs.items()},
        }))
        _run_child(spec, phase, kill=True)
        if phase not in {"committed", "cleanup"}:
            _run_child(spec, "recover", kill=True)  # recovery is itself restartable
        _run_child(spec, "restart")
        _run_child(spec, "restart")
        if phase in {"committed", "cleanup"}:
            for index, path in enumerate(fixture.final_paths, 1):
                assert path.read_bytes() == fixture.generated_outputs[index].read_bytes()
            assert not fixture.old_variant.exists()
            assert fixture.paths.timeline_json.exists()
        else:
            assert {p.name: p.read_bytes() for p in fixture.paths.audio_segments_dir.glob("*.wav")} == before_audio
            if existing:
                assert fixture.paths.timeline_json.read_bytes() == before_timeline
            else:
                assert not fixture.paths.timeline_json.exists()
        fixture._assert_transaction_cleaned()
    finally:
        fixture.doCleanups()


def test_recovery_failure_blocks_api_startup(monkeypatch):
    import asyncio
    from app import main

    def fail_recovery():
        raise OSError("fixture unavailable recovery backup")

    monkeypatch.setattr(main, "recover_all_tts_publish_transactions", fail_recovery)

    async def start():
        async with main.lifespan(main.app):
            pytest.fail("Requests must not be served after failed canonical recovery")

    with pytest.raises(OSError, match="unavailable recovery backup"):
        asyncio.run(start())
