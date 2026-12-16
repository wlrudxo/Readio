"""One TTS generation run: the single-run lock, cancellable job registry, job manifest, checkpoint publishing, and the run lifecycle."""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..ui_error import UiError, error_message
from .project_service import BookPaths, get_book_paths
from .tts_runtime_service import create_tts_job_dir, plan_synthesis_batches, remove_tts_job_dir
from ..utils.files import read_json, write_json


TTS_GENERATION_LOCK = threading.Lock()


def acquire_tts_generation_slot(*, blocking: bool = False) -> bool:
    return TTS_GENERATION_LOCK.acquire(blocking=blocking)


def release_tts_generation_slot(*, acquired: bool = True) -> None:
    if acquired:
        TTS_GENERATION_LOCK.release()


@dataclass
class TtsJobState:
    job_id: str
    book_id: str
    cancel_flag_path: Path | None = None
    finished: bool = False


class TtsJobRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, TtsJobState] = {}

    def create(self, book_id: str) -> TtsJobState:
        job = TtsJobState(job_id=uuid.uuid4().hex, book_id=book_id)
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def attach_cancel_flag(self, job_id: str, cancel_flag_path: Path) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.cancel_flag_path = cancel_flag_path

    def request_cancel(self, *, book_id: str, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.book_id != book_id or job.finished:
                raise UiError(404, "TTS job is not active", "errors.notActive")
            cancel_flag_path = job.cancel_flag_path

            if cancel_flag_path is None:
                raise UiError(409, "TTS job is not ready to cancel yet", "errors.cannotStop")
            # Finish must wait for the flag write before removing this run directory.
            cancel_flag_path.parent.mkdir(parents=True, exist_ok=True)
            cancel_flag_path.write_text("cancelled\n", encoding="utf-8")
        return {"book_id": book_id, "job_id": job_id, "cancel_requested": True}

    def finish(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.finished = True
            self._jobs.pop(job_id, None)


TTS_JOB_REGISTRY = TtsJobRegistry()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _history_manifest_path(cache_dir: Path, job_id: str) -> Path:
    return cache_dir / "tts_job_manifests" / f"{job_id}.json"


def get_tts_manifest(*, cache_dir: Path, job_id: str) -> dict[str, Any] | None:
    payload = read_json(_history_manifest_path(cache_dir, job_id), default=None)
    return payload if isinstance(payload, dict) else None


def _run_manifest_path(run_dir: Path) -> Path:
    return run_dir / "manifest.json"


def create_tts_manifest(
    *,
    cache_dir: Path,
    run_dir: Path,
    book_id: str,
    job_id: str,
    selected: list[dict[str, Any]],
    generation_settings: dict[str, Any],
    requested_worker_count: int,
    input_project_revision: int,
    input_fingerprint: str,
) -> dict[str, Any]:
    now = _now_iso()
    manifest = {
        "schema_version": 2,
        "book_id": book_id,
        "job_id": job_id,
        "status": "planned",
        "created_at": now,
        "updated_at": now,
        "run_dir": str(run_dir),
        "history_manifest_path": str(_history_manifest_path(cache_dir, job_id)),
        "run_dir_removed": False,
        "selected_count": len(selected),
        "segment_nos": [int(item["segment_no"]) for item in selected],
        "skip_count": sum(1 for item in selected if bool(item.get("skip_tts", False))),
        "generation_settings": generation_settings,
        "input_project_revision": int(input_project_revision),
        "input_fingerprint": str(input_fingerprint),
        "requested_worker_count": int(requested_worker_count),
        "normalized_worker_count": None,
        "completed_segment_nos": [],
        "checkpointed_segment_nos": [],
        "checkpoint_count": 0,
        "last_checkpoint_at": None,
        "published_segments": [],
        "error": None,
    }
    write_json(_history_manifest_path(cache_dir, job_id), manifest)
    write_json(
        _run_manifest_path(run_dir),
        {
            "schema_version": 1,
            "owner_pid": os.getpid(),
            "book_id": book_id,
            "job_id": job_id,
            "history_manifest_path": manifest["history_manifest_path"],
        },
    )
    return manifest


def read_tts_manifest(*, cache_dir: Path, job_id: str) -> dict[str, Any]:
    payload = get_tts_manifest(cache_dir=cache_dir, job_id=job_id)
    if payload is None:
        raise ValueError(f"TTS job manifest is missing: {_history_manifest_path(cache_dir, job_id)}")
    return payload


def update_tts_manifest(
    *,
    cache_dir: Path,
    job_id: str,
    **updates: Any,
) -> dict[str, Any]:
    manifest = read_tts_manifest(cache_dir=cache_dir, job_id=job_id)
    manifest.update(updates)
    manifest["updated_at"] = _now_iso()
    write_json(_history_manifest_path(cache_dir, job_id), manifest)
    return manifest


CheckpointPublisher = Callable[[list[dict[str, Any]], dict[int, Path]], dict[str, Any]]


class TtsCheckpointCoordinator:
    def __init__(
        self,
        *,
        selected: list[dict[str, Any]],
        publisher: CheckpointPublisher,
        time_interval_sec: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._selected_by_segment_no = {
            int(item["segment_no"]): dict(item)
            for item in selected
        }
        self._selection_order = {
            int(item["segment_no"]): index
            for index, item in enumerate(selected)
        }
        self._publisher = publisher
        self._time_interval_sec = max(1.0, float(time_interval_sec))
        self._clock = clock
        self._last_checkpoint_at = clock()
        self._pending_segment_nos: set[int] = set()
        self._pending_outputs: dict[int, Path] = {}
        self._checkpointed_segment_nos: set[int] = set()
        self._published_segments: list[str] = []
        self._warnings: list[dict[str, Any]] = []
        self._checkpoint_count = 0

    @property
    def checkpoint_count(self) -> int:
        return self._checkpoint_count

    @property
    def pending_count(self) -> int:
        return len(self._pending_segment_nos)

    @property
    def checkpointed_segment_nos(self) -> set[int]:
        return set(self._checkpointed_segment_nos)

    @property
    def published_segments(self) -> list[str]:
        return list(self._published_segments)

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._warnings]

    @property
    def should_flush(self) -> bool:
        return bool(self._pending_segment_nos) and self._clock() - self._last_checkpoint_at >= self._time_interval_sec

    def record_segment_completion(self, event: dict[str, Any]) -> None:
        segment_no = int(event["segment_no"])
        if segment_no not in self._selected_by_segment_no:
            raise ValueError(f"Checkpoint completion is outside the selected run: {segment_no}")
        if segment_no in self._checkpointed_segment_nos:
            return

        self._pending_segment_nos.add(segment_no)
        output_wav = str(event.get("output_wav") or "").strip()
        if output_wav:
            self._pending_outputs[segment_no] = Path(output_wav)

    def flush(self) -> dict[str, Any] | None:
        if not self._pending_segment_nos:
            return None

        segment_nos = sorted(
            self._pending_segment_nos,
            key=lambda segment_no: self._selection_order[segment_no],
        )
        selected = [self._selected_by_segment_no[segment_no] for segment_no in segment_nos]
        generated_outputs = {
            segment_no: self._pending_outputs[segment_no]
            for segment_no in segment_nos
            if segment_no in self._pending_outputs
        }
        result = self._publisher(selected, generated_outputs)

        for path in result.get("published_segments", []):
            normalized = str(path or "").strip()
            if normalized and normalized not in self._published_segments:
                self._published_segments.append(normalized)
        for warning in result.get("warnings", []):
            if isinstance(warning, dict):
                self._warnings.append(dict(warning))

        self._checkpointed_segment_nos.update(segment_nos)
        self._pending_segment_nos.difference_update(segment_nos)
        for segment_no in segment_nos:
            self._pending_outputs.pop(segment_no, None)
        self._checkpoint_count += 1
        self._last_checkpoint_at = self._clock()
        return result


@dataclass(frozen=True)
class TtsGenerationRunContext:
    paths: BookPaths
    run_dir: Path
    cancel_flag_path: Path


def start_tts_generation_run(
    *,
    book_id: str,
    job_id: str,
    selected: list[dict[str, Any]],
    generation_settings: dict[str, Any],
    requested_worker_count: int,
    input_project_revision: int,
    input_fingerprint: str,
) -> TtsGenerationRunContext:
    paths = get_book_paths(book_id)
    run_dir = create_tts_job_dir(paths.runtime_cache_dir)
    create_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        run_dir=run_dir,
        book_id=book_id,
        job_id=job_id,
        selected=selected,
        generation_settings=generation_settings,
        requested_worker_count=requested_worker_count,
        input_project_revision=input_project_revision,
        input_fingerprint=input_fingerprint,
    )
    cancel_flag_path = run_dir / "cancel.requested"
    TTS_JOB_REGISTRY.attach_cancel_flag(job_id, cancel_flag_path)
    return TtsGenerationRunContext(paths=paths, run_dir=run_dir, cancel_flag_path=cancel_flag_path)


def mark_tts_generation_run_running(
    *,
    paths: BookPaths,
    job_id: str,
    requested_worker_count: int,
    selected: list[dict[str, Any]],
    checkpoint: str,
) -> int:
    requested_worker_count = max(1, min(4, int(requested_worker_count or 1)))
    _, normalized_worker_count = plan_synthesis_batches(selected, checkpoint, requested_worker_count)
    update_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
        status="running",
        requested_worker_count=requested_worker_count,
        normalized_worker_count=normalized_worker_count,
    )
    return requested_worker_count


def mark_tts_generation_run_failed(
    *,
    book_id: str,
    job_id: str,
    run_dir: Path | None,
    error: BaseException,
) -> None:
    if run_dir is None:
        return
    detail = getattr(error, "detail", None)
    detail_message = detail.get("message") if isinstance(detail, dict) else detail
    error_payload: dict[str, Any] = {
        "type": type(error).__name__,
        "message": str(detail_message or error),
    }
    if isinstance(error, UiError):
        error_payload.update(error_message(error))
    if isinstance(detail, dict):
        error_payload["detail"] = detail
        if detail.get("code"):
            error_payload["code"] = str(detail["code"])
    update_tts_manifest(
        cache_dir=get_book_paths(book_id).runtime_cache_dir,
        job_id=job_id,
        status="failed",
        error=error_payload,
    )


def record_tts_generation_checkpoint(
    *,
    paths: BookPaths,
    job_id: str,
    segment_nos: list[int],
    published_segments: list[str],
) -> dict[str, Any]:
    manifest = read_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
    )
    completed_segment_nos = sorted(
        {
            *(int(value) for value in manifest.get("completed_segment_nos", [])),
            *(int(value) for value in segment_nos),
        }
    )
    checkpointed_segment_nos = sorted(
        {
            *(int(value) for value in manifest.get("checkpointed_segment_nos", [])),
            *(int(value) for value in segment_nos),
        }
    )
    cumulative_published = list(
        dict.fromkeys(
            [
                *(str(value) for value in manifest.get("published_segments", [])),
                *(str(value) for value in published_segments),
            ]
        )
    )
    return update_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
        status="running",
        completed_segment_nos=completed_segment_nos,
        checkpointed_segment_nos=checkpointed_segment_nos,
        checkpoint_count=int(manifest.get("checkpoint_count") or 0) + 1,
        last_checkpoint_at=_now_iso(),
        published_segments=cumulative_published,
    )


def finish_tts_generation_run(
    *,
    book_id: str,
    job_id: str,
    run_dir: Path | None,
) -> None:
    TTS_JOB_REGISTRY.finish(job_id)
    if run_dir is None:
        return
    paths = get_book_paths(book_id)
    manifest = read_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
    )
    status = str(manifest.get("status") or "")
    updates: dict[str, Any] = {"run_dir_removed": False}
    if status in {"planned", "running", "checkpointing", "finalizing"}:
        updates.update({"status": "interrupted", "interrupted_at": _now_iso()})
    if status in {"completed", "cancelled"}:
        updates["run_dir_removed"] = remove_tts_job_dir(run_dir, reason="generation_finished")
        if updates["run_dir_removed"]:
            updates["run_dir"] = None
    update_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
        **updates,
    )


def complete_tts_generation_run(
    *,
    book_id: str,
    paths: BookPaths,
    job_id: str,
    selected: list[dict[str, Any]],
    coordinator: TtsCheckpointCoordinator,
    worker_result: dict[str, Any],
    cancelled: bool,
) -> dict[str, Any]:
    """Summarize a run whose completed segments were all published by checkpoints."""
    published_segment_nos = coordinator.checkpointed_segment_nos
    final_selected = [item for item in selected if int(item["segment_no"]) in published_segment_nos]
    if not cancelled and len(final_selected) != len(selected):
        raise RuntimeError(
            f"TTS run finished without publishing every selected segment: "
            f"{len(final_selected)}/{len(selected)}"
        )
    skip_count = sum(1 for item in final_selected if bool(item.get("skip_tts", False)))
    result: dict[str, Any] = {
        "book_id": book_id,
        "status": "cancelled" if cancelled else "generated",
        "selected_count": len(final_selected),
        "skip_count": skip_count,
        "synthesized_count": len(final_selected) - skip_count,
        "segment_nos": [int(item["segment_no"]) for item in final_selected],
        "published_segments": coordinator.published_segments,
        "warnings": coordinator.warnings,
    }
    if cancelled:
        result["cancelled"] = True
        result["requested_count"] = len(selected)
    update_tts_manifest(
        cache_dir=paths.runtime_cache_dir,
        job_id=job_id,
        status="cancelled" if cancelled else "completed",
        schema_version=3,
        worker_result={
            key: value for key, value in worker_result.items()
            if key in {"segment_count", "completed_count", "cancelled"}
        },
        completed_segment_nos=sorted(int(value) for value in worker_result.get("completed_segment_nos", [])),
        final_segment_nos=result["segment_nos"],
        published_segments=result["published_segments"],
        cancelled=cancelled,
        result={key: value for key, value in result.items() if key not in {"published_segments", "segment_nos"}},
    )
    return {**result, "stdout_tail": str(worker_result.get("captured_stdout_tail") or "")[-2000:]}
