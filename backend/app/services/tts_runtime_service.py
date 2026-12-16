from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Callable, Generator, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..config import LOCAL_RUNTIME_ROOT, LOCAL_TTS_WORK_DIR, ROOT_DIR, resolve_irodori_tts_dir
from ..utils.files import read_json, write_json
from .tts_model_service import get_tts_model, runtime_configuration_key
FFMPEG_SHARED_BIN_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Microsoft"
    / "WinGet"
    / "Packages"
    / "Gyan.FFmpeg.Shared_Microsoft.Winget.Source_8wekyb3d8bbwe",
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Microsoft"
    / "WinGet"
    / "Packages"
    / "BtbN.FFmpeg.GPL.Shared_Microsoft.Winget.Source_8wekyb3d8bbwe",
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Microsoft"
    / "WinGet"
    / "Packages"
    / "BtbN.FFmpeg.LGPL.Shared_Microsoft.Winget.Source_8wekyb3d8bbwe",
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Microsoft"
    / "WinGet"
    / "Packages"
    / "yt-dlp.FFmpeg.Shared_Microsoft.Winget.Source_8wekyb3d8bbwe",
]
FFMPEG_SHARED_BIN_ENV = "AI_AUDIOBOOK_FFMPEG_SHARED_BIN"
WORKER_SCRIPT = ROOT_DIR / "backend" / "scripts" / "irodori_tts_worker.py"
WORKER_READY_TIMEOUT_SEC = float(os.environ.get("AI_AUDIOBOOK_TTS_WORKER_READY_TIMEOUT_SEC", "180"))
WORKER_MESSAGE_TIMEOUT_SEC = float(os.environ.get("AI_AUDIOBOOK_TTS_WORKER_MESSAGE_TIMEOUT_SEC", "900"))
# Worker stderr (tracebacks, CUDA errors) is the only record of why a worker died.
WORKER_LOG_DIR = LOCAL_RUNTIME_ROOT / "logs"
WORKER_LOG_MAX_BYTES = 5 * 1024 * 1024
TTS_WORKER_PROTOCOL_VERSION = 3
logger = logging.getLogger(__name__)
_WINDOWS_PATH_KEYS = {
    "cache_dir",
    "cancel_flag",
    "checkpoint",
    "output_dir",
    "output_wav",
    "ref_wavs",
    "reference_cache_dir",
    "segments",
    "speaker_labels",
    "voice_map",
}


def _safe_output_component(value: Any, *, fallback: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_", "."} else "_"
        for char in str(value or "").strip()
    ).strip("._")
    return cleaned or fallback


def normalize_worker_output_paths(raw: Any) -> dict[int, Path]:
    if not isinstance(raw, dict):
        return {}
    outputs: dict[int, Path] = {}
    for key, value in raw.items():
        try:
            segment_no = int(key)
        except (TypeError, ValueError):
            continue
        output_path = str(value or "").strip()
        if output_path:
            outputs[segment_no] = Path(from_worker_path(output_path))
    return outputs


def _running_under_wsl() -> bool:
    if os.name == "nt":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def _looks_like_windows_path(value: str) -> bool:
    if len(value) >= 3 and value[1:3] in {":\\", ":/"} and value[0].isalpha():
        return True
    return value.startswith("\\\\")


def _worker_uses_windows_paths(irodori_python: Path) -> bool:
    return os.name == "nt" or (_running_under_wsl() and irodori_python.suffix.lower() == ".exe")


def _wslpath(mode: str, path: str) -> str:
    try:
        return subprocess.check_output(
            ["wslpath", mode, path],
            text=True,
            encoding="utf-8",
            errors="replace",
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return path


def to_worker_path(path: str | Path, *, windows_worker: bool) -> str:
    value = str(path)
    if not windows_worker or os.name == "nt" or not _running_under_wsl():
        return value
    if value.startswith("/mnt/") or value.startswith("/home/"):
        return _wslpath("-w", value)
    return value


def from_worker_path(path: str | Path) -> str:
    value = str(path)
    if os.name == "nt" or not _running_under_wsl() or not _looks_like_windows_path(value):
        return value
    return _wslpath("-u", value)


def _payload_for_worker(value: Any, *, windows_worker: bool, key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {
            str(child_key): _payload_for_worker(
                child_value,
                windows_worker=windows_worker,
                key=str(child_key),
            )
            for child_key, child_value in value.items()
        }
    if isinstance(value, list):
        return [
            _payload_for_worker(item, windows_worker=windows_worker, key=key)
            for item in value
        ]
    if isinstance(value, str) and key in _WINDOWS_PATH_KEYS:
        return to_worker_path(value, windows_worker=windows_worker)
    return value


def remove_tts_job_dir(run_dir: Path, *, reason: str) -> bool:
    if run_dir.parent.name != "tts_jobs":
        logger.warning("Refusing to remove unexpected TTS job dir path: %s", run_dir)
        return False
    if not run_dir.exists():
        return True
    try:
        shutil.rmtree(run_dir)
        logger.info("Removed TTS job dir reason=%s path=%s", reason, run_dir)
        return True
    except OSError:
        logger.exception("Failed to remove TTS job dir reason=%s path=%s", reason, run_dir)
        return False


def _process_is_alive(pid: int) -> bool:
    if os.name == "nt":
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            # Access denied is not evidence that another process has stopped.
            return ctypes.get_last_error() == 5
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reconcile_interrupted_tts_jobs() -> None:
    """Record abandoned jobs without deleting recoverable WAVs or active CLI jobs.

    Worker lifetime belongs to its owner (Windows Job Object / stdin EOF), so a
    new backend must never kill every other process using the same worker script.
    """
    for manifest_path in LOCAL_TTS_WORK_DIR.glob("*/manifest.json"):
        run = read_json(manifest_path)
        owner_pid = run.get("owner_pid")  # Pre-owner manifests are abandoned jobs.
        if owner_pid and _process_is_alive(owner_pid):
            continue
        history_path = Path(run["history_manifest_path"])
        if not history_path.exists():
            logger.warning("TTS history manifest missing: %s", history_path)
            continue
        manifest = read_json(history_path)
        if manifest["status"] not in {"planned", "running", "checkpointing", "finalizing"}:
            continue
        interrupted_at = datetime.now(timezone.utc).isoformat()
        write_json(history_path, {
            **manifest,
            "status": "interrupted",
            "interrupted_at": interrupted_at,
            "updated_at": interrupted_at,
            "run_dir_removed": False,
        })


def create_tts_job_dir(cache_dir: Path) -> Path:  # noqa: ARG001
    job_name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{uuid.uuid4().hex[:8]}"
    run_dir = LOCAL_TTS_WORK_DIR / job_name
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def resolve_irodori_python() -> Path:
    try:
        irodori_tts_dir = resolve_irodori_tts_dir()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    candidates = [
        irodori_tts_dir / ".venv" / "Scripts" / "python.exe",
        irodori_tts_dir / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.exists():
            logger.info("Using external Irodori runtime: python=%s source=%s", candidate, irodori_tts_dir)
            return candidate
    searched = ", ".join(str(path) for path in candidates)
    raise HTTPException(status_code=500, detail=f"Irodori python missing. Checked: {searched}")


def _is_ffmpeg_shared_bin(path: Path) -> bool:
    try:
        return path.is_dir() and any(path.glob("avcodec*.dll")) and any(path.glob("avformat*.dll"))
    except OSError:
        return False


def _resolve_ffmpeg_shared_bin() -> Path | None:
    ffmpeg_executable = shutil.which("ffmpeg")
    if ffmpeg_executable:
        ffmpeg_bin = Path(ffmpeg_executable).resolve().parent
        if _is_ffmpeg_shared_bin(ffmpeg_bin):
            return ffmpeg_bin

    for root in FFMPEG_SHARED_BIN_CANDIDATES:
        for candidate in sorted(root.glob("ffmpeg-*-shared/bin"), reverse=True):
            if _is_ffmpeg_shared_bin(candidate):
                return candidate
    return None


def resolve_ffmpeg_shared_bin() -> Path | None:
    """Return the installed FFmpeg shared-build bin directory, when available."""
    return _resolve_ffmpeg_shared_bin()


def build_subprocess_env() -> dict[str, str]:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
    }
    ffmpeg_shared_bin = resolve_ffmpeg_shared_bin()
    if ffmpeg_shared_bin is not None:
        env["PATH"] = str(ffmpeg_shared_bin) + os.pathsep + env.get("PATH", "")
        env[FFMPEG_SHARED_BIN_ENV] = str(ffmpeg_shared_bin)
    else:
        logger.warning("FFmpeg shared build not found; torchcodec may fail to load on Windows.")
    return env


_IS_WINDOWS = os.name == "nt"

if _IS_WINDOWS:
    from ..utils.windows_job import CREATE_SUSPENDED, close_job, create_kill_on_close_job, resume_process


class IrodoriSegmentWorker:
    def __init__(self, worker_id: int) -> None:
        self.worker_id = worker_id
        self.process: subprocess.Popen[str] | None = None
        self.windows_worker = False
        self._job: int | None = None
        self._log = None
        self._lock = threading.Lock()

    @property
    def log_path(self) -> Path:
        return WORKER_LOG_DIR / f"tts_worker_{self.worker_id}.log"

    def _open_log(self):
        WORKER_LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = self.log_path
        mode = "w" if path.exists() and path.stat().st_size > WORKER_LOG_MAX_BYTES else "a"
        log = path.open(mode, encoding="utf-8", errors="replace")
        log.write(f"\n=== worker {self.worker_id} start {datetime.now().isoformat(timespec='seconds')} ===\n")
        log.flush()
        return log

    def _drop_locked(self) -> None:
        process = self.process
        self.process = None
        job = self._job
        self._job = None
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        # Closing the job handle terminates any process still in the job (e.g. the
        # child interpreter the venv launcher spawned), not just the tracked one.
        if job is not None and _IS_WINDOWS:
            try:
                close_job(job)
            except Exception:
                logger.exception("Failed to close TTS worker job object")
        if process is not None:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        logger.exception("Failed to close TTS worker pipe")
        if self._log is not None:
            log = self._log
            self._log = None
            try:
                log.close()
            except OSError:
                logger.exception("Failed to close TTS worker log")

    def _readline(self, *, timeout_sec: float, phase: str) -> str:
        process = self.process
        if process is None or process.stdout is None:
            return ""
        line_queue: queue.Queue[str | BaseException] = queue.Queue(maxsize=1)

        def read_line() -> None:
            try:
                line_queue.put(process.stdout.readline())
            except BaseException as exc:
                line_queue.put(exc)

        thread = threading.Thread(target=read_line, daemon=True)
        thread.start()
        try:
            result = line_queue.get(timeout=timeout_sec)
        except queue.Empty as exc:
            self._drop_locked()
            raise HTTPException(
                status_code=504,
                detail=f"TTS worker {self.worker_id} timed out waiting for {phase} after {timeout_sec:.0f}s",
            ) from exc
        if isinstance(result, BaseException):
            self._drop_locked()
            raise HTTPException(status_code=500, detail=f"TTS worker {self.worker_id} read failed: {result}") from result
        return result

    def ensure(self) -> None:
        with self._lock:
            if self.process is not None and self.process.poll() is None:
                return
            self._drop_locked()
            irodori_python = resolve_irodori_python()
            self.windows_worker = _worker_uses_windows_paths(irodori_python)
            self._log = self._open_log()
            try:
                process = subprocess.Popen(
                    [
                        to_worker_path(irodori_python, windows_worker=self.windows_worker),
                        to_worker_path(WORKER_SCRIPT, windows_worker=self.windows_worker),
                    ],
                    cwd=to_worker_path(ROOT_DIR, windows_worker=self.windows_worker),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=self._log,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=build_subprocess_env(),
                    bufsize=1,
                    creationflags=CREATE_SUSPENDED if _IS_WINDOWS else 0,
                )
            except BaseException:
                self._drop_locked()
                raise
            self.process = process
            # On Windows the process is created suspended so it can be placed in a
            # kill-on-close job *before* it spawns the real interpreter; then resumed.
            # Resume always runs, even if the job binding fails, so the worker starts.
            if _IS_WINDOWS:
                try:
                    self._job = create_kill_on_close_job(process)
                except Exception:
                    logger.exception("Failed to bind TTS worker to job object")
                    self._job = None
                finally:
                    try:
                        resume_process(process)
                    except Exception:
                        logger.exception("Failed to resume TTS worker process")
            ready_line = self._readline(timeout_sec=WORKER_READY_TIMEOUT_SEC, phase="startup")
            try:
                ready_payload = json.loads(ready_line)
            except json.JSONDecodeError as exc:
                self._drop_locked()
                raise HTTPException(
                    status_code=500,
                    detail=f"TTS worker {self.worker_id} returned invalid ready payload: {exc}.",
                ) from exc
            if ready_payload.get("type") != "ready":
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"Unexpected TTS worker ready payload: {ready_payload!r}")
            if ready_payload.get("schema_version") != TTS_WORKER_PROTOCOL_VERSION:
                self._drop_locked()
                raise HTTPException(
                    status_code=500,
                    detail=(
                        f"TTS worker protocol mismatch: expected {TTS_WORKER_PROTOCOL_VERSION}, "
                        f"got {ready_payload.get('schema_version')!r}"
                    ),
                )
            logger.info("TTS segment worker started id=%s pid=%s", self.worker_id, ready_payload.get("pid"))

    def shutdown(self) -> None:
        with self._lock:
            process = self.process
            if process is None or process.poll() is not None or process.stdin is None:
                self._drop_locked()
                return
            request_id = uuid.uuid4().hex
            try:
                process.stdin.write(
                    json.dumps(
                        {
                            "schema_version": TTS_WORKER_PROTOCOL_VERSION,
                            "command": "shutdown",
                            "request_id": request_id,
                        }
                    )
                    + "\n"
                )
                process.stdin.flush()
                self._readline(timeout_sec=10, phase="shutdown")
            except Exception:
                pass
            self._drop_locked()

    def synthesize_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ensure()
        return self._request("synthesize_batch", payload, phase="batch synthesis response")

    def configure(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ensure()
        return self._request("configure", payload, phase="worker configuration response")

    def _request(self, command: str, payload: dict[str, Any], *, phase: str) -> dict[str, Any]:
        with self._lock:
            process = self.process
            if process is None or process.stdin is None or process.stdout is None:
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"TTS worker {self.worker_id} stdio is unavailable")
            request_id = uuid.uuid4().hex
            try:
                process.stdin.write(
                    json.dumps(
                        {
                            "schema_version": TTS_WORKER_PROTOCOL_VERSION,
                            "command": command,
                            "request_id": request_id,
                            "payload": _payload_for_worker(
                                payload,
                                windows_worker=self.windows_worker,
                            ),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                process.stdin.flush()
            except OSError:
                self._drop_locked()
                raise
            raw_line = self._readline(timeout_sec=WORKER_MESSAGE_TIMEOUT_SEC, phase=phase)
            if not raw_line:
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"TTS worker {self.worker_id} exited. See {self.log_path}")
            try:
                message = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"TTS worker returned invalid JSON: {raw_line[-400:]!r}") from exc
            if str(message.get("request_id") or "") != request_id:
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"TTS worker request_id mismatch: {message!r}")
            if message.get("type") != "result":
                self._drop_locked()
                raise HTTPException(status_code=500, detail=f"Unexpected TTS worker payload: {message!r}")
            if not bool(message.get("ok")):
                stage = "모델 준비 실패" if command == "configure" else "합성 실패"
                raise HTTPException(
                    status_code=500,
                    detail={
                        "message": f"{stage} · {message.get('error_type')}: {message.get('error')}",
                        "ui": {"code": "generation.modelFailed" if command == "configure" else "generation.synthesisFailed",
                               "params": [f"{message.get('error_type')}: {message.get('error')}"]},
                        "error_type": message.get("error_type"),
                        "error": message.get("error"),
                    },
                )
            result = message.get("result")
            if not isinstance(result, dict):
                raise HTTPException(status_code=500, detail="TTS worker returned invalid segment result")
            return result


# One DiT pass per sampling step serves the whole batch; a single segment is
# dominated by per-kernel launch overhead rather than GPU compute. Each model's
# catalog `batchSize` caps the batch so its activations fit in VRAM.
TTS_BATCH_WINDOW = 32


def synthesis_groups(items: list[dict[str, Any]], *, batch_size: int) -> list[list[tuple[int, dict[str, Any]]]]:
    """Split job items (1-based job index kept) into worker batch requests.

    Each 32-item window is sorted by text length so a batch pads little
    while the job still advances roughly in reading order.
    """
    indexed = list(enumerate(items, start=1))
    groups = []
    for start in range(0, len(indexed), TTS_BATCH_WINDOW):
        window = sorted(indexed[start : start + TTS_BATCH_WINDOW], key=lambda pair: len(pair[1].get("tts_text") or ""))
        groups.extend(window[offset : offset + batch_size] for offset in range(0, len(window), batch_size))
    return groups


def plan_synthesis_batches(items: list[dict[str, Any]], checkpoint: str, worker_limit: int):
    groups = synthesis_groups(items, batch_size=get_tts_model(checkpoint)["batchSize"])
    speech_batches = sum(any(not item.get("skip_tts") for _, item in group) for group in groups)
    return groups, min(worker_limit, speech_batches)


class IrodoriWorkerPoolManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._workers: list[IrodoriSegmentWorker] = []
        self._runtime_key: tuple | None = None

    def ensure_minimum_pool(self, count: int) -> list[IrodoriSegmentWorker]:
        desired = max(1, min(4, int(count)))
        with self._lock:
            while len(self._workers) < desired:
                self._workers.append(IrodoriSegmentWorker(len(self._workers) + 1))
            workers = self._workers[:desired]
        for worker in workers:
            worker.ensure()
        return list(workers)

    def shutdown(self) -> None:
        with self._lock:
            workers = self._workers
            self._workers = []
            self._runtime_key = None
        for worker in workers:
            worker.shutdown()

    def iter_synthesize_segments(
        self,
        *,
        worker_count: int | None,
        base_payload: dict[str, Any],
        items: list[dict[str, Any]],
        cancel_flag_path: Path,
        on_segment_complete: Callable[[dict[str, Any]], None] | None = None,
    ) -> Iterator[dict[str, Any]]:
        # Sample playback has no worker setting and must not shrink an existing pool.
        limit = max(1, min(4, int(worker_count or 1)))
        groups, active_count = plan_synthesis_batches(items, base_payload["checkpoint"], limit)
        if worker_count is not None:
            with self._lock:
                excess = self._workers[limit:]
                del self._workers[limit:]
            for worker in excess:
                worker.shutdown()
        workers = []
        if active_count and not cancel_flag_path.exists():
            runtime_key = runtime_configuration_key(base_payload)
            if self._runtime_key is not None and self._runtime_key != runtime_key:
                # Retire every old model, including idle extra workers retained by
                # a previous batch, before any new model allocates GPU memory.
                self.shutdown()
            self._runtime_key = runtime_key
            # Idle extra workers stay loaded for the next batch with the same runtime.
            workers = self.ensure_minimum_pool(active_count)
        for index, worker in enumerate(workers, start=1):
            yield {
                "type": "phase",
                "phase": "model_loading",
                "message": f"Irodori worker {index}/{len(workers)} 모델 준비 중",
                "ui": {"code": "generation.workerLoading", "params": [index, len(workers)]},
                "total": len(items),
            }
            if cancel_flag_path.exists():
                break
            worker.configure(base_payload)
            yield {
                "type": "phase",
                "phase": "model_loaded",
                "message": f"Irodori worker {index}/{len(workers)} 준비 완료",
                "ui": {"code": "generation.workerReady", "params": [index, len(workers)]},
                "total": len(items),
            }
        worker_queue: queue.Queue[IrodoriSegmentWorker] = queue.Queue()
        for worker in workers:
            worker_queue.put(worker)

        voice_map = json.loads(Path(str(base_payload["voice_map"])).read_text(encoding="utf-8"))
        output_dir = Path(str(base_payload["output_dir"]))
        segment_out_dir = output_dir / "segments"
        total = len(items)
        completed = 0
        completed_segment_nos: list[int] = []
        output_wavs_by_segment_no: dict[str, str] = {}
        stdout_tails: list[str] = []
        cancelled = False

        seed_base = int(base_payload["seed_base"] if base_payload.get("seed_base") is not None else 424242)

        def segment_payload(index: int, item: dict[str, Any]) -> dict[str, Any]:
            segment_no = int(item["segment_no"])
            speaker = str(item["speaker"])
            speaker_component = _safe_output_component(speaker, fallback="speaker")
            return {
                "item": item,
                "output_wav": str(segment_out_dir / f"{index:02d}_{segment_no:06d}_{speaker_component}.wav"),
                "ref_wavs": voice_map[speaker]["ref_wavs"],
                "reference_clips": voice_map[speaker]["reference_clips"],
                "reference_cache_key": voice_map[speaker]["runtime_fingerprint"],
                # The seed follows the job position, not the batch a segment lands in.
                "seed": seed_base + index - 1,
            }

        stopped = threading.Event()

        def run_group(batch_no: int, group: list[tuple[int, dict[str, Any]]]) -> list[dict[str, Any]]:
            if stopped.is_set() or cancel_flag_path.exists():
                return [{"skipped_cancel": True, "segment_no": int(item["segment_no"])} for _, item in group]
            results = [
                {"skipped_tts": True, "segment_no": int(item["segment_no"])}
                for _, item in group
                if bool(item.get("skip_tts", False))
            ]
            pending = [(index, item) for index, item in group if not bool(item.get("skip_tts", False))]
            if not pending:
                return results
            worker = worker_queue.get()
            try:
                if stopped.is_set() or cancel_flag_path.exists():
                    return results + [{"skipped_cancel": True, "segment_no": int(item["segment_no"])} for _, item in pending]
                try:
                    batch_result = worker.synthesize_batch({
                        **base_payload,
                        "cache_dir": str(base_payload["reference_cache_dir"]),
                        "batch_segments": [segment_payload(index, item) for index, item in pending],
                    })
                except HTTPException as exc:
                    stopped.set()
                    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
                    message = f"{batch_no}번 배치 · {detail['message']}"
                    reason = detail.get("error") or detail["message"]
                    ui = {"code": "generation.batch", "params": [batch_no, reason]}
                    if detail.get("error_type") == "OutOfMemoryError" or "out of memory" in message.lower():
                        model = get_tts_model(base_payload["checkpoint"])
                        ui = {"code": "generation.memory", "params": [model["label"], model["batchSize"], batch_no, reason]}
                        message = (f"GPU 메모리 부족 · {model['label']} 배치 크기({model['batchSize']})를 "
                                   f"낮춰 보세요. {message}")
                    raise HTTPException(exc.status_code, {**detail, "ui": ui, "batch_no": batch_no, "message": message}) from exc
                except BaseException:
                    stopped.set()
                    raise
                segment_results = list(batch_result["results"])
                segment_results[-1]["captured_stdout_tail"] = batch_result.get("captured_stdout_tail")
                return results + segment_results
            finally:
                worker_queue.put(worker)

        executor = ThreadPoolExecutor(max_workers=max(1, len(workers)), thread_name_prefix="irodori-segment")
        try:
            futures = [executor.submit(run_group, n, group) for n, group in enumerate(groups, 1)]
            for result in (result for future in as_completed(futures) for result in future.result()):
                if result.get("skipped_cancel"):
                    cancelled = True
                    continue
                completed += 1
                segment_no = int(result["segment_no"])
                completed_segment_nos.append(segment_no)
                output_wav = str(result.get("output_wav") or "").strip()
                if output_wav:
                    output_wavs_by_segment_no[str(segment_no)] = output_wav
                stdout_tail = result.get("captured_stdout_tail")
                if stdout_tail:
                    stdout_tails.append(str(stdout_tail))
                    stdout_tails = stdout_tails[-4:]
                if on_segment_complete is not None:
                    on_segment_complete(
                        {
                            "segment_no": segment_no,
                            "output_wav": output_wav or None,
                            "skipped_tts": bool(result.get("skipped_tts", False)),
                        }
                    )
                yield {"type": "progress", "current": completed, "total": total, "segment_no": segment_no}
        finally:
            # A failed batch or a closed stream must not leave queued batches running:
            # each would relaunch a dead worker and synthesize audio no job publishes.
            stopped.set()
            executor.shutdown(wait=True, cancel_futures=True)

        yield {
            "type": "worker_result",
            "result": {
                "segment_count": total,
                "completed_count": completed,
                "completed_segment_nos": completed_segment_nos,
                "output_wavs_by_segment_no": output_wavs_by_segment_no,
                "cancelled": cancelled or cancel_flag_path.exists(),
                "captured_stdout_tail": "\n".join(stdout_tails)[-2000:],
                "output_dir": str(output_dir),
            },
        }


PARALLEL_WORKER_MANAGER = IrodoriWorkerPoolManager()


def iter_tts_worker_events(
    *,
    worker_count: int | None,
    base_payload: dict[str, Any],
    items: list[dict[str, Any]],
    cancel_flag_path: Path,
    on_segment_complete: Callable[[dict[str, Any]], None] | None = None,
) -> Generator[dict[str, Any], None, dict[str, Any]]:
    worker_result: dict[str, Any] | None = None
    worker_events = PARALLEL_WORKER_MANAGER.iter_synthesize_segments(
        worker_count=worker_count,
        base_payload=base_payload,
        items=items,
        cancel_flag_path=cancel_flag_path,
        on_segment_complete=on_segment_complete,
    )
    try:
        for event in worker_events:
            if event.get("type") == "worker_result":
                worker_result = event["result"]
                continue
            yield event
    finally:
        worker_events.close()

    if worker_result is None:
        raise HTTPException(status_code=500, detail="TTS worker completed without result")
    return worker_result
