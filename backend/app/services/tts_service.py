from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError, error_message
from .tts_generation_settings_service import DEFAULT_IRODORI_WORKER_COUNT
from ..config import LOCAL_TTS_SAMPLES_DIR
from .character_cast_service import get_character_cast_index
from .project_service import BookPaths, get_book_paths, load_book, normalize_book_id
from .project_state_service import acquire_project_operation, read_project_revision
from .reference_voice_service import resolve_reference_voice_asset
from .tts_audio_service import (
    DEFAULT_PARAGRAPH_BREAK_PAUSE_MS,
    DEFAULT_SAME_SPEAKER_PAUSE_MS,
    DEFAULT_SPEAKER_CHANGE_PAUSE_MS,
    annotate_inter_segment_pauses,
)
from .tts_generation_plan_service import select_generation_items
from .tts_generation_settings_service import (
    DEFAULT_CHECKPOINT,
    DEFAULT_CFG_GUIDANCE_MODE,
    DEFAULT_CFG_SCALE_SPEAKER,
    DEFAULT_MAX_REF_SECONDS,
    DEFAULT_PRECISION_MODE,
    DEFAULT_REF_NORMALIZE_DB,
    DEFAULT_SEED_BASE,
    normalize_generation_settings_snapshot,
    optional_float,
)
from .tts_runtime_service import iter_tts_worker_events, normalize_worker_output_paths
from .tts_worker_payload_service import build_synthesis_worker_payload
from .tts_model_service import resolve_num_steps
from .tts_finalize_service import finalize_synthesis_run
from .tts_run_service import (
    TTS_JOB_REGISTRY,
    TtsCheckpointCoordinator,
    acquire_tts_generation_slot,
    complete_tts_generation_run,
    finish_tts_generation_run,
    mark_tts_generation_run_failed,
    mark_tts_generation_run_running,
    record_tts_generation_checkpoint,
    release_tts_generation_slot,
    start_tts_generation_run,
)
from ..utils.jsonl import emit_json_line
from .tts_rules_service import resolve_tts_rules

logger = logging.getLogger(__name__)

# Checkpoints are paced by time only: a segment-count trigger is redundant with a
# time trigger at typical synthesis speeds and only adds Google Drive churn.
TTS_CHECKPOINT_TIME_INTERVAL_SEC = 180.0


def cleanup_old_tts_samples(samples_dir: Path = LOCAL_TTS_SAMPLES_DIR, *, keep: int = 30) -> dict[str, int]:
    if keep < 0:
        raise ValueError("keep must be non-negative")
    if not samples_dir.exists():
        return {"removed": 0, "failed": 0}
    sample_dirs = sorted(
        [path for path in samples_dir.iterdir() if path.is_dir()],
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    failed = 0
    for sample_dir in sample_dirs[keep:]:
        try:
            shutil.rmtree(sample_dir)
            removed += 1
        except OSError:
            failed += 1
            logger.exception("Failed to remove old TTS sample cache path=%s", sample_dir)
    return {"removed": removed, "failed": failed}


def synthesize_reference_voice_sample(
    *,
    text: str,
    ref_audio: str,
    checkpoint: str = DEFAULT_CHECKPOINT,
    num_steps: int | None = None,
    precision_mode: str = DEFAULT_PRECISION_MODE,
    seed_base: int = DEFAULT_SEED_BASE,
    max_ref_seconds: float = DEFAULT_MAX_REF_SECONDS,
    ref_normalize_db: float = DEFAULT_REF_NORMALIZE_DB,
    cfg_guidance_mode: str = DEFAULT_CFG_GUIDANCE_MODE,
    cfg_scale_speaker: float = DEFAULT_CFG_SCALE_SPEAKER,
    truncation_factor: float | None = None,
    rescale_k: float | None = None,
    rescale_sigma: float | None = None,
) -> Iterator[dict[str, Any]]:
    num_steps = resolve_num_steps(checkpoint, num_steps)
    raw_text = str(text or "").strip()
    if not raw_text:
        raise UiError(400, "Sample text is required", "errors.sampleText")

    raw_ref_audio = str(ref_audio or "").strip()
    if not raw_ref_audio:
        raise UiError(400, "Reference audio is required", "errors.reference")

    lock_acquired = acquire_tts_generation_slot(blocking=False)
    if not lock_acquired:
        raise UiError(409, "Another TTS generation job is already running", "errors.busy")
    try:
        segment_uid = f"sample_{uuid.uuid4().hex[:12]}"
        sample_item: dict[str, Any] = {
            "segment_no": 1,
            "segment_uid": segment_uid,
            "content_kind": "text",
            "text_kind": "body",
            "text": raw_text,
            "tts_text": raw_text,
            "speaker": "sample",
            "skip_tts": False,
        }

        samples_dir = LOCAL_TTS_SAMPLES_DIR
        run_dir = samples_dir / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        run_dir.mkdir(parents=True, exist_ok=True)
        cleanup_old_tts_samples(samples_dir)

        worker_payload, normalized_precision_mode = build_synthesis_worker_payload(
            run_dir=run_dir,
            selected=[sample_item],
            raw_voice_map={
                "sample": {
                    "speaker_key": "sample",
                    "name": Path(raw_ref_audio).stem,
                    "ref_audio": raw_ref_audio,
                },
            },
            checkpoint=checkpoint,
            num_steps=num_steps,
            precision_mode=precision_mode,
            same_speaker_pause_ms=0,
            paragraph_break_pause_ms=0,
            speaker_change_pause_ms=0,
            seed_base=seed_base,
            max_ref_seconds=max_ref_seconds,
            ref_normalize_db=ref_normalize_db,
            cfg_guidance_mode=cfg_guidance_mode,
            cfg_scale_speaker=cfg_scale_speaker,
            truncation_factor=truncation_factor,
            rescale_k=rescale_k,
            rescale_sigma=rescale_sigma,
        )

        worker_result = yield from iter_tts_worker_events(
            worker_count=None,
            base_payload=worker_payload,
            items=[sample_item],
            cancel_flag_path=run_dir / "cancel.requested",
        )

        generated_outputs = normalize_worker_output_paths(worker_result.get("output_wavs_by_segment_no"))
        audio_path = generated_outputs.get(1)
        if audio_path is None:
            raise HTTPException(status_code=500, detail="TTS sample worker did not report output path")
        if not audio_path.exists():
            raise HTTPException(status_code=500, detail="TTS sample audio file was not created")

        yield {
            "type": "complete",
            "result": {
                "status": "generated",
                "ref_audio": raw_ref_audio,
                "text": raw_text,
                "tts_text": raw_text,
                "seed_base": int(seed_base),
                "checkpoint": checkpoint,
                "num_steps": int(num_steps),
                "precision_mode": normalized_precision_mode,
                "ref_normalize_db": float(ref_normalize_db),
                "cfg_guidance_mode": str(cfg_guidance_mode),
                "cfg_scale_speaker": float(cfg_scale_speaker),
                "truncation_factor": optional_float(truncation_factor),
                "rescale_k": optional_float(rescale_k),
                "rescale_sigma": optional_float(rescale_sigma),
                "audio_path": str(audio_path),
                "merged_audio_path": str(run_dir / "sample_merged.wav"),
                "generated_at": datetime.now(timezone.utc).isoformat(),
            },
        }
    finally:
        release_tts_generation_slot()


def stream_reference_voice_sample(
    **kwargs: Any,
) -> Iterator[str]:
    try:
        for event in synthesize_reference_voice_sample(**kwargs):
            yield emit_json_line(event)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        yield emit_json_line(
            {
                "type": "error",
                **error_message(exc),
                "message": str(detail.get("message") or "TTS sample generation failed"),
            }
        )
    except Exception as exc:
        logger.exception("TTS sample streaming generation crashed")
        yield emit_json_line(
            {
                "type": "error",
                "message": f"{type(exc).__name__}: {exc}",
            }
        )


def _build_raw_voice_map(
    book_id: str,
    *,
    selected: list[dict[str, Any]],
) -> dict[str, Any]:
    required_speakers = set()
    for item in selected:
        if item.get("skip_tts"):
            continue
        if not item.get("speaker"):
            raise UiError(400, f"Speaker missing for segment {item['segment_no']}", "errors.speaker", item['segment_no'])
        required_speakers.add(item["speaker"])
    if not required_speakers:
        return {}

    cast = get_character_cast_index(book_id)
    raw_voice_map = {}
    for speaker in sorted(required_speakers):
        if speaker not in cast:
            raise UiError(400, f"Character cast entry missing for selected speaker '{speaker}'", "errors.cast", speaker)
        entry = cast[speaker]
        if not entry["ref_audio"]:
            raise UiError(400, f"Reference clips missing for speaker '{speaker}'", "errors.referenceClips", speaker)
        asset = resolve_reference_voice_asset(entry["ref_audio"])
        raw_voice_map[speaker] = {
            "speaker_key": speaker,
            "name": entry["name"] or asset["display_name"],
            **asset,
        }
    return raw_voice_map


def _build_tts_input_fingerprint(
    *,
    selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    rules_snapshot: tuple[dict[str, Any], dict[str, Any]],
    generation_settings_snapshot: dict[str, Any],
) -> str:
    global_rules, book_rules = rules_snapshot

    def behavior_rules(rules: dict[str, Any]) -> dict[str, Any]:
        return {
            "scene_break_pause_ms": rules.get("scene_break_pause_ms"),
            "items": [
                {
                    "mode": item.get("mode"),
                    "pattern": item.get("pattern"),
                    "replace": item.get("replace"),
                    "pause_ms": item.get("pause_ms"),
                    "enabled": bool(item.get("enabled", True)),
                }
                for item in rules.get("items", [])
                if isinstance(item, dict)
            ],
        }

    payload = {
        "selected": selected,
        "raw_voice_map": raw_voice_map,
        "global_tts_rules": behavior_rules(global_rules),
        "book_tts_rules": behavior_rules(book_rules),
        # Ruby settings, gaiji text, and kana-size corrections all change what TTS reads.
        "book_ruby": book_rules["ruby"],
        "generation_settings": generation_settings_snapshot,
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _stale_tts_project_error(
    *,
    book_id: str,
    expected_revision: int,
    current_revision: int,
    expected_fingerprint: str,
    current_fingerprint: str | None,
    stale_reason: str,
) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "stale_tts_project_revision",
            "ui": {"code": "generation.stale"},
            "message": (
                "Project inputs changed while TTS audio was being generated; "
                "generated files were not published."
            ),
            "book_id": normalize_book_id(book_id),
            "expected_revision": int(expected_revision),
            "current_revision": int(current_revision),
            "expected_input_fingerprint": str(expected_fingerprint),
            "current_input_fingerprint": current_fingerprint,
            "stale_reason": str(stale_reason),
        },
    )


def _require_tts_generation_inputs_current_locked(
    *,
    book_id: str,
    selected: list[dict[str, Any]],
    generation_settings_snapshot: dict[str, Any],
    input_project_revision: int,
    input_fingerprint: str,
    same_speaker_pause_ms: int,
    paragraph_break_pause_ms: int,
    speaker_change_pause_ms: int,
) -> None:
    current_revision = read_project_revision(book_id)
    if current_revision != int(input_project_revision):
        raise _stale_tts_project_error(
            book_id=book_id,
            expected_revision=input_project_revision,
            current_revision=current_revision,
            expected_fingerprint=input_fingerprint,
            current_fingerprint=None,
            stale_reason="project_revision_changed",
        )

    current_rules_snapshot = resolve_tts_rules(book_id)
    try:
        current_selected = select_generation_items(
            book_id,
            segment_nos=[int(item["segment_no"]) for item in selected],
            rules_snapshot=current_rules_snapshot,
        )
        current_selected = annotate_inter_segment_pauses(
            current_selected,
            same_speaker_pause_ms=same_speaker_pause_ms,
            paragraph_break_pause_ms=paragraph_break_pause_ms,
            speaker_change_pause_ms=speaker_change_pause_ms,
        )
        current_raw_voice_map = _build_raw_voice_map(
            book_id,
            selected=current_selected,
        )
    except HTTPException as exc:
        raise _stale_tts_project_error(
            book_id=book_id,
            expected_revision=input_project_revision,
            current_revision=current_revision,
            expected_fingerprint=input_fingerprint,
            current_fingerprint=None,
            stale_reason="project_inputs_unavailable",
        ) from exc

    current_fingerprint = _build_tts_input_fingerprint(
        selected=current_selected,
        raw_voice_map=current_raw_voice_map,
        rules_snapshot=current_rules_snapshot,
        generation_settings_snapshot=generation_settings_snapshot,
    )
    if current_fingerprint != input_fingerprint:
        raise _stale_tts_project_error(
            book_id=book_id,
            expected_revision=input_project_revision,
            current_revision=current_revision,
            expected_fingerprint=input_fingerprint,
            current_fingerprint=current_fingerprint,
            stale_reason="tts_input_fingerprint_changed",
        )


def _history_after_publish_error(error: OSError) -> HTTPException:
    return HTTPException(500, detail={
        "code": "tts_history_after_publish",
        "ui": {"code": "generation.history", "params": [str(error)]},
        "message": f"생성 결과가 반영됐지만 작업 이력을 저장하지 못했습니다. {error}",
    })


def _publish_tts_generation_checkpoint_if_current(
    *,
    book_id: str,
    paths: BookPaths,
    job_id: str,
    validation_selected: list[dict[str, Any]],
    checkpoint_selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    generation_settings_snapshot: dict[str, Any],
    generated_outputs: dict[int, Path],
    input_project_revision: int,
    input_fingerprint: str,
    same_speaker_pause_ms: int,
    paragraph_break_pause_ms: int,
    speaker_change_pause_ms: int,
) -> dict[str, Any]:
    with acquire_project_operation(book_id, "tts_generation_checkpoint", blocking=True):
        _require_tts_generation_inputs_current_locked(
            book_id=book_id,
            selected=validation_selected,
            generation_settings_snapshot=generation_settings_snapshot,
            input_project_revision=input_project_revision,
            input_fingerprint=input_fingerprint,
            same_speaker_pause_ms=same_speaker_pause_ms,
            paragraph_break_pause_ms=paragraph_break_pause_ms,
            speaker_change_pause_ms=speaker_change_pause_ms,
        )
        result = finalize_synthesis_run(
            book_id,
            paths=paths,
            selected=checkpoint_selected,
            raw_voice_map=raw_voice_map,
            generation_settings_snapshot=generation_settings_snapshot,
            generated_outputs=generated_outputs,
        )
        try:
            record_tts_generation_checkpoint(
                paths=paths,
                job_id=job_id,
                segment_nos=[int(item["segment_no"]) for item in checkpoint_selected],
                published_segments=result.get("published_segments", []),
            )
        except OSError as exc:
            raise _history_after_publish_error(exc) from exc
        return result


def _generate_synthesis_events(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
    segment_nos: list[int] | None = None,
    segment_uids: dict[int, str] | None = None,
    checkpoint: str = DEFAULT_CHECKPOINT,
    num_steps: int | None = None,
    precision_mode: str = DEFAULT_PRECISION_MODE,
    irodori_worker_count: int = DEFAULT_IRODORI_WORKER_COUNT,
    same_speaker_pause_ms: int = 250,
    paragraph_break_pause_ms: int = 450,
    speaker_change_pause_ms: int = 500,
    seed_base: int = DEFAULT_SEED_BASE,
    max_ref_seconds: float = DEFAULT_MAX_REF_SECONDS,
    ref_normalize_db: float = DEFAULT_REF_NORMALIZE_DB,
    cfg_guidance_mode: str = DEFAULT_CFG_GUIDANCE_MODE,
    cfg_scale_speaker: float = DEFAULT_CFG_SCALE_SPEAKER,
    truncation_factor: float | None = None,
    rescale_k: float | None = None,
    rescale_sigma: float | None = None,
) -> Iterator[dict[str, Any]]:
    num_steps = resolve_num_steps(checkpoint, num_steps)
    started_at = time.perf_counter()
    run_dir: Path | None = None
    worker_events = None
    generation_settings_snapshot = normalize_generation_settings_snapshot(
        {
            "checkpoint": checkpoint,
            "num_steps": num_steps,
            "precision_mode": precision_mode,
            "seed_base": seed_base,
            "max_ref_seconds": max_ref_seconds,
            "ref_normalize_db": ref_normalize_db,
            "cfg_guidance_mode": cfg_guidance_mode,
            "cfg_scale_speaker": cfg_scale_speaker,
            "truncation_factor": truncation_factor,
            "rescale_k": rescale_k,
            "rescale_sigma": rescale_sigma,
        }
    )
    with acquire_project_operation(book_id, "tts_generation_snapshot", blocking=True):
        load_book(book_id)
        input_project_revision = read_project_revision(book_id)
        rules_snapshot = resolve_tts_rules(book_id)
        selected = select_generation_items(
            book_id,
            start_segment_no=start_segment_no,
            end_segment_no=end_segment_no,
            limit=limit,
            offset=offset,
            speakers=speakers,
            kinds=kinds,
            only_unprocessed=only_unprocessed,
            segment_nos=segment_nos,
            segment_uids=segment_uids,
            rules_snapshot=rules_snapshot,
        )
        raw_voice_map = _build_raw_voice_map(
            book_id,
            selected=selected,
        )
        selected_with_pauses = annotate_inter_segment_pauses(
            selected,
            same_speaker_pause_ms=same_speaker_pause_ms,
            paragraph_break_pause_ms=paragraph_break_pause_ms,
            speaker_change_pause_ms=speaker_change_pause_ms,
        )
        input_fingerprint = _build_tts_input_fingerprint(
            selected=selected_with_pauses,
            raw_voice_map=raw_voice_map,
            rules_snapshot=rules_snapshot,
            generation_settings_snapshot=generation_settings_snapshot,
        )
    skip_count = sum(1 for item in selected if bool(item.get("skip_tts", False)))
    synthesized_count = max(0, len(selected) - skip_count)
    result = None
    job = TTS_JOB_REGISTRY.create(book_id)
    lock_acquired = False
    try:
        lock_acquired = acquire_tts_generation_slot(blocking=False)
        if not lock_acquired:
            raise UiError(409, "Another TTS generation job is already running", "errors.busy")
        run_context = start_tts_generation_run(
            book_id=book_id,
            job_id=job.job_id,
            selected=selected_with_pauses,
            generation_settings=generation_settings_snapshot,
            requested_worker_count=irodori_worker_count,
            input_project_revision=input_project_revision,
            input_fingerprint=input_fingerprint,
        )
        paths = run_context.paths
        run_dir = run_context.run_dir
        cancel_flag_path = run_context.cancel_flag_path
        yield {
            "type": "job",
            "job_id": job.job_id,
            "cancel_endpoint": f"/books/{book_id}/generate/jobs/{job.job_id}/cancel",
            "input_project_revision": input_project_revision,
            "input_fingerprint": input_fingerprint,
        }
        worker_payload, _normalized_precision_mode = build_synthesis_worker_payload(
            run_dir=run_dir,
            selected=selected_with_pauses,
            raw_voice_map=raw_voice_map,
            checkpoint=checkpoint,
            num_steps=num_steps,
            precision_mode=precision_mode,
            same_speaker_pause_ms=same_speaker_pause_ms,
            paragraph_break_pause_ms=paragraph_break_pause_ms,
            speaker_change_pause_ms=speaker_change_pause_ms,
            seed_base=seed_base,
            max_ref_seconds=max_ref_seconds,
            ref_normalize_db=ref_normalize_db,
            cfg_guidance_mode=cfg_guidance_mode,
            cfg_scale_speaker=cfg_scale_speaker,
            truncation_factor=truncation_factor,
            rescale_k=rescale_k,
            rescale_sigma=rescale_sigma,
            cancel_flag_path=cancel_flag_path,
        )
        logger.info(
            "TTS generate started book_id=%s selected=%s synthesized=%s skip=%s run_dir=%s",
            book_id,
            len(selected),
            synthesized_count,
            skip_count,
            run_dir,
        )
        worker_limit = mark_tts_generation_run_running(
            paths=paths,
            job_id=job.job_id,
            requested_worker_count=irodori_worker_count,
            selected=selected_with_pauses,
            checkpoint=checkpoint,
        )

        # Every completed segment is published through checkpoints; the last flush publishes the rest.
        def publish_checkpoint(
            checkpoint_selected: list[dict[str, Any]],
            checkpoint_outputs: dict[int, Path],
        ) -> dict[str, Any]:
            return _publish_tts_generation_checkpoint_if_current(
                book_id=book_id,
                paths=paths,
                job_id=job.job_id,
                validation_selected=selected_with_pauses,
                checkpoint_selected=checkpoint_selected,
                raw_voice_map=raw_voice_map,
                generation_settings_snapshot=generation_settings_snapshot,
                generated_outputs=checkpoint_outputs,
                input_project_revision=input_project_revision,
                input_fingerprint=input_fingerprint,
                same_speaker_pause_ms=same_speaker_pause_ms,
                paragraph_break_pause_ms=paragraph_break_pause_ms,
                speaker_change_pause_ms=speaker_change_pause_ms,
            )

        coordinator = TtsCheckpointCoordinator(
            selected=selected_with_pauses,
            publisher=publish_checkpoint,
            time_interval_sec=TTS_CHECKPOINT_TIME_INTERVAL_SEC,
        )
        worker_events = iter_tts_worker_events(
            worker_count=worker_limit,
            base_payload=worker_payload,
            items=selected_with_pauses,
            cancel_flag_path=cancel_flag_path,
            on_segment_complete=coordinator.record_segment_completion,
        )
        def flush_checkpoint(*, final: bool, cancelled: bool = False) -> Iterator[dict[str, Any]]:
            count = coordinator.pending_count
            if not count:
                return
            if cancelled:
                message = f"중지 처리 중 · 미저장 세그먼트 {count}개 반영"
            elif final:
                message = f"마지막 세그먼트 {count}개 저장 중"
            else:
                message = f"중간 저장 중 · 세그먼트 {count}개"
            yield {
                "type": "phase",
                "phase": "cancel_checkpoint" if cancelled else "checkpoint_publishing",
                "message": message,
                "ui": {"code": "generation.stop" if cancelled else "generation.last" if final else "generation.saving",
                       "params": [count]},
                "total": len(selected_with_pauses),
                "cancellable": not final,
            }
            coordinator.flush()
            if not final and not cancel_flag_path.exists():
                yield {
                    "type": "phase",
                    "phase": "checkpoint_published",
                    "ui": {"code": "generation.saved", "params": [count]},
                    "message": f"중간 저장 완료 · 세그먼트 {count}개",
                    "total": len(selected_with_pauses),
                }

        while True:
            try:
                event = next(worker_events)
            except StopIteration as stop:
                worker_result = stop.value
                break
            yield event
            if event.get("type") == "progress" and coordinator.should_flush:
                yield from flush_checkpoint(final=False)

        # Wait for an accepted cancellation to finish writing before taking the final snapshot.
        TTS_JOB_REGISTRY.finish(job.job_id)
        cancelled = bool(worker_result.get("cancelled", False)) or cancel_flag_path.exists()
        yield from flush_checkpoint(final=True, cancelled=cancelled)
        elapsed_sec = time.perf_counter() - started_at
        try:
            result = complete_tts_generation_run(
                book_id=book_id,
                paths=paths,
                job_id=job.job_id,
                selected=selected_with_pauses,
                coordinator=coordinator,
                worker_result=worker_result,
                cancelled=cancelled,
            )
        except OSError as exc:
            if coordinator.checkpoint_count:
                raise _history_after_publish_error(exc) from exc
            raise
        logger.info(
            "TTS generate finished book_id=%s selected=%s synthesized=%s skip=%s checkpoints=%s elapsed=%.3fs",
            book_id,
            len(selected),
            synthesized_count,
            skip_count,
            coordinator.checkpoint_count,
            elapsed_sec,
        )
    except Exception as exc:
        mark_tts_generation_run_failed(
            book_id=book_id,
            job_id=job.job_id,
            run_dir=run_dir,
            error=exc,
        )
        raise
    finally:
        try:
            if worker_events is not None:
                try:
                    # Stop queued synthesis before closing the generator's worker pool.
                    if worker_events.gi_frame is not None and run_dir is not None and run_dir.is_dir():
                        (run_dir / "cancel.requested").touch()
                finally:
                    worker_events.close()
        finally:
            try:
                finish_tts_generation_run(book_id=book_id, job_id=job.job_id, run_dir=run_dir)
            except OSError as exc:
                if result and result["selected_count"]:
                    raise _history_after_publish_error(exc) from exc
                raise
            finally:
                release_tts_generation_slot(acquired=lock_acquired)
    yield {"type": "complete", "result": result}


def stream_synthesize_selection(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
    segment_nos: list[int] | None = None,
    segment_uids: dict[int, str] | None = None,
    checkpoint: str = DEFAULT_CHECKPOINT,
    num_steps: int | None = None,
    precision_mode: str = DEFAULT_PRECISION_MODE,
    irodori_worker_count: int = DEFAULT_IRODORI_WORKER_COUNT,
    same_speaker_pause_ms: int = 250,
    paragraph_break_pause_ms: int = 450,
    speaker_change_pause_ms: int = 500,
    seed_base: int = DEFAULT_SEED_BASE,
    max_ref_seconds: float = DEFAULT_MAX_REF_SECONDS,
    ref_normalize_db: float = DEFAULT_REF_NORMALIZE_DB,
    cfg_guidance_mode: str = DEFAULT_CFG_GUIDANCE_MODE,
    cfg_scale_speaker: float = DEFAULT_CFG_SCALE_SPEAKER,
    truncation_factor: float | None = None,
    rescale_k: float | None = None,
    rescale_sigma: float | None = None,
) -> Iterator[str]:
    try:
        for event in _generate_synthesis_events(
            book_id,
            start_segment_no=start_segment_no,
            end_segment_no=end_segment_no,
            limit=limit,
            offset=offset,
            speakers=speakers,
            kinds=kinds,
            only_unprocessed=only_unprocessed,
            segment_nos=segment_nos,
            segment_uids=segment_uids,
            checkpoint=checkpoint,
            num_steps=num_steps,
            precision_mode=precision_mode,
            irodori_worker_count=irodori_worker_count,
            same_speaker_pause_ms=same_speaker_pause_ms,
            paragraph_break_pause_ms=paragraph_break_pause_ms,
            speaker_change_pause_ms=speaker_change_pause_ms,
            seed_base=seed_base,
            max_ref_seconds=max_ref_seconds,
            ref_normalize_db=ref_normalize_db,
            cfg_guidance_mode=cfg_guidance_mode,
            cfg_scale_speaker=cfg_scale_speaker,
            truncation_factor=truncation_factor,
            rescale_k=rescale_k,
            rescale_sigma=rescale_sigma,
        ):
            yield emit_json_line(event)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        error_payload: dict[str, Any] = {
            "type": "error",
            **error_message(exc),
            "message": str(detail.get("message") or "TTS generation failed"),
        }
        for key in (
            "code",
            "batch_no",
            "error_type",
            "error",
            "book_id",
            "expected_revision",
            "current_revision",
            "expected_input_fingerprint",
            "current_input_fingerprint",
            "stale_reason",
        ):
            if key in detail:
                error_payload[key] = detail[key]
        if "stdout" in detail:
            error_payload["stdout_tail"] = str(detail["stdout"])[-4000:]
        yield emit_json_line(error_payload)
    except Exception as exc:
        logger.exception("TTS streaming generation crashed for book_id=%s", book_id)
        yield emit_json_line(
            {
                "type": "error",
                "message": f"{type(exc).__name__}: {exc}",
            }
        )
