import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import tts_runtime_service as runtime


@pytest.mark.parametrize("failure_phase", ["write", "flush"])
def test_failed_request_write_releases_worker_resources(monkeypatch, failure_phase):
    worker = runtime.IrodoriSegmentWorker(1)
    failure = BrokenPipeError("worker closed input")

    class FailingInput(io.StringIO):
        def write(self, value):
            if failure_phase == "write":
                raise failure
            return super().write(value)

        def flush(self):
            if failure_phase == "flush":
                raise failure
            return super().flush()

    stdin, stdout, log = FailingInput(), io.StringIO(), io.StringIO()
    released = []
    worker.process = SimpleNamespace(
        stdin=stdin, stdout=stdout, stderr=None,
        kill=lambda: released.append("kill"), wait=lambda **kwargs: 0,
    )
    worker._log = log
    worker._job = 789
    monkeypatch.setattr(runtime, "_IS_WINDOWS", True)
    monkeypatch.setattr(runtime, "close_job", released.append, raising=False)
    with pytest.raises(BrokenPipeError) as caught:
        worker._request("configure", {}, phase="configuration")
    assert caught.value is failure
    assert stdin.closed and stdout.closed and log.closed
    assert worker.process is None and worker._log is None and worker._job is None
    assert released == ["kill", 789]


def test_successful_request_keeps_worker_available(monkeypatch):
    worker = runtime.IrodoriSegmentWorker(1)
    stdin, stdout, log = io.StringIO(), io.StringIO(), io.StringIO()
    process = SimpleNamespace(stdin=stdin, stdout=stdout, stderr=None)
    worker.process, worker._log = process, log

    def reply(**kwargs):
        request = json.loads(stdin.getvalue())
        assert request["command"] == "configure"
        return json.dumps({"type": "result", "request_id": request["request_id"],
                           "ok": True, "result": {"configured": True}})

    monkeypatch.setattr(worker, "_readline", reply)
    assert worker._request("configure", {}, phase="configuration") == {"configured": True}
    assert worker.process is process and worker._log is log
    assert not any(stream.closed for stream in (stdin, stdout, log))


def test_drop_closes_pipes_log_and_job_once(monkeypatch):
    worker = runtime.IrodoriSegmentWorker(1)
    streams = [io.StringIO() for _ in range(3)]
    worker.process = SimpleNamespace(stdin=streams[0], stdout=streams[1], stderr=None,
                                     kill=lambda: None, wait=lambda **kwargs: 0)
    worker._log = streams[2]
    worker._job = 123
    closed_jobs = []
    monkeypatch.setattr(runtime, "_IS_WINDOWS", True)
    monkeypatch.setattr(runtime, "close_job", closed_jobs.append, raising=False)
    worker._drop_locked()
    worker._drop_locked()
    assert all(stream.closed for stream in streams)
    assert worker._log is None and worker.process is None
    assert closed_jobs == [123]


def test_broken_pipe_close_still_releases_other_handles():
    worker = runtime.IrodoriSegmentWorker(1)
    output, log = io.StringIO(), io.StringIO()

    def broken_pipe():
        raise BrokenPipeError("worker already exited")

    worker.process = SimpleNamespace(stdin=SimpleNamespace(close=broken_pipe), stdout=output, stderr=None,
                                     kill=lambda: None, wait=lambda **kwargs: 0)
    worker._log = log
    worker._drop_locked()
    assert output.closed and log.closed and worker._log is None


def test_failed_restart_releases_old_job_and_new_log(monkeypatch):
    worker = runtime.IrodoriSegmentWorker(1)
    old_log, new_log = io.StringIO(), io.StringIO()
    worker._log = old_log
    worker._job = 456
    worker.process = SimpleNamespace(poll=lambda: 1, stdin=None, stdout=None, stderr=None,
                                     kill=lambda: None, wait=lambda **kwargs: 1)
    closed_jobs = []
    monkeypatch.setattr(runtime, "_IS_WINDOWS", True)
    monkeypatch.setattr(runtime, "close_job", closed_jobs.append, raising=False)
    monkeypatch.setattr(runtime, "resolve_irodori_python", lambda: Path("C:/fake/python.exe"))
    monkeypatch.setattr(runtime, "build_subprocess_env", lambda: {})
    monkeypatch.setattr(worker, "_open_log", lambda: new_log)

    def cannot_start(*args, **kwargs):
        raise OSError("worker executable unavailable")

    monkeypatch.setattr(runtime.subprocess, "Popen", cannot_start)
    with pytest.raises(OSError, match="worker executable unavailable"):
        worker.ensure()
    assert closed_jobs == [456]
    assert old_log.closed and new_log.closed
    assert worker._log is None and worker.process is None
