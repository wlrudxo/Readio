from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import LOCAL_VOICE_SOURCE_SETS_DIR, LOCAL_VOICE_TEST_RUNS_DIR
from ..utils.files import read_json, write_json
from .reference_voice_service import (
    ALLOWED_REFERENCE_VOICE_SUFFIXES,
    _stored_suffix,
    list_voice_library_items,
    resolve_reference_voice_asset,
)
from .tts_runtime_service import normalize_worker_output_paths
from .tts_run_service import acquire_tts_generation_slot, release_tts_generation_slot
from .tts_worker_payload_service import build_synthesis_worker_payload
from .tts_generation_settings_service import normalize_generation_settings_snapshot
from .tts_runtime_service import iter_tts_worker_events, plan_synthesis_batches

VOICE_SOURCE_SETS_DIR = LOCAL_VOICE_SOURCE_SETS_DIR
VOICE_TEST_RUNS_DIR = LOCAL_VOICE_TEST_RUNS_DIR
VOICE_SOURCE_SET_SCHEMA_VERSION = 2
VOICE_TEST_RUN_SCHEMA_VERSION = 2
REFERENCE_SET_SPEAKER_KEY = "reference_set"
IMPORT_FILTER_MIN_TOTAL_SECONDS = 120.0
IMPORT_FILTER_LONG_CLIP_SECONDS = 30.0
IMPORT_FILTER_SHORT_CLIP_SECONDS = 2.0
logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def cleanup_old_voice_test_runs(
    runs_dir: Path | None = None,
    *,
    keep: int = 10,
) -> dict[str, int]:
    if keep < 0:
        raise ValueError("keep must be non-negative")
    resolved_runs_dir = runs_dir or VOICE_TEST_RUNS_DIR
    if not resolved_runs_dir.exists():
        return {"removed": 0, "failed": 0}
    run_dirs = sorted(
        [path for path in resolved_runs_dir.iterdir() if path.is_dir()],
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    failed = 0
    for run_dir in run_dirs[keep:]:
        try:
            shutil.rmtree(run_dir)
            removed += 1
        except OSError:
            failed += 1
            logger.exception("Failed to remove old voice test cache path=%s", run_dir)
    return {"removed": removed, "failed": failed}


def _slugify(value: str, fallback: str = "item") -> str:
    normalized = str(value or "").strip().lower()
    normalized = re.sub(r"[^a-z0-9가-힣ぁ-んァ-ヶ一-龯_-]+", "-", normalized)
    normalized = re.sub(r"-+", "-", normalized).strip("-_")
    return normalized or fallback


def _safe_child_path(base_dir: Path, relative_path: str) -> Path:
    base = base_dir.resolve()
    resolved = (base / relative_path).resolve()
    if resolved != base and base not in resolved.parents:
        raise HTTPException(status_code=400, detail="Invalid voice test path")
    return resolved


def _manifest_path(source_set_id: str) -> Path:
    return _safe_child_path(VOICE_SOURCE_SETS_DIR, f"{source_set_id}/manifest.json")


def _load_source_set(source_set_id: str) -> dict[str, Any]:
    manifest_path = _manifest_path(source_set_id)
    if not manifest_path.is_file():
        raise UiError(404, f"Voice source set not found: {source_set_id}", "errors.sourceSet", source_set_id)
    payload = read_json(manifest_path, default={})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail=f"Voice source set manifest is invalid: {source_set_id}")
    if payload.get("schema_version") != VOICE_SOURCE_SET_SCHEMA_VERSION or not isinstance(payload.get("clips"), list):
        raise HTTPException(status_code=500, detail=f"Voice source set contract is invalid: {source_set_id}")
    return payload


def _clip_id(relative_path: str) -> str:
    digest = hashlib.sha1(relative_path.encode("utf-8")).hexdigest()[:12]
    stem = _slugify(Path(relative_path).stem, "voice")
    return f"{stem}-{digest}"


def _wav_duration_sec(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as wav_file:
            frame_rate = wav_file.getframerate()
            if frame_rate <= 0:
                return None
            return float(wav_file.getnframes()) / float(frame_rate)
    except (OSError, EOFError, wave.Error):
        return None


def _probe_audio_duration_sec(path: Path) -> float | None:
    if path.suffix.lower() == ".wav":
        duration = _wav_duration_sec(path)
        if duration is not None:
            return duration
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        duration = float(result.stdout.strip())
    except ValueError:
        return None
    return duration if duration > 0 else None


def get_voice_source_set(source_set_id: str) -> dict[str, Any]:
    return _load_source_set(source_set_id)


def _duration_filter_exclusions(durations: list[float | None]) -> dict[int, str]:
    total_seconds = sum(duration for duration in durations if duration is not None)
    if total_seconds <= IMPORT_FILTER_MIN_TOTAL_SECONDS:
        return {}

    exclusions: dict[int, str] = {}
    long_candidates = sorted(
        (
            (index, duration)
            for index, duration in enumerate(durations)
            if duration is not None and duration >= IMPORT_FILTER_LONG_CLIP_SECONDS
        ),
        key=lambda item: (-item[1], item[0]),
    )
    short_candidates = sorted(
        (
            (index, duration)
            for index, duration in enumerate(durations)
            if duration is not None and duration <= IMPORT_FILTER_SHORT_CLIP_SECONDS
        ),
        key=lambda item: (item[1], item[0]),
    )

    for reason, candidates in (
        ("duration_filter_long", long_candidates),
        ("duration_filter_short", short_candidates),
    ):
        for index, duration in candidates:
            if total_seconds - duration < IMPORT_FILTER_MIN_TOTAL_SECONDS:
                continue
            exclusions[index] = reason
            total_seconds -= duration
    return exclusions


def import_voice_source_files(
    file_paths: list[str],
    source_set_id: str | None = None,
    *,
    filter_extreme_durations: bool = False,
) -> dict[str, Any]:
    if not file_paths:
        raise UiError(400, "No files provided", "errors.noFiles")

    # Resolve the target set: append to an existing one when source_set_id points
    # at a stored manifest, otherwise create a fresh set.
    existing_manifest: dict[str, Any] | None = None
    if source_set_id and _manifest_path(source_set_id).is_file():
        existing_manifest = _load_source_set(source_set_id)

    if existing_manifest is not None:
        normalized_id = str(existing_manifest.get("id") or source_set_id)
    elif source_set_id:
        normalized_id = _slugify(source_set_id, "voice-source")
    else:
        run_suffix = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        normalized_id = f"files-{run_suffix}"

    target_dir = _safe_child_path(VOICE_SOURCE_SETS_DIR, normalized_id)
    files_dir = target_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    existing_clips: list[dict[str, Any]] = []
    if existing_manifest is not None:
        raw_existing = existing_manifest.get("clips")
        if isinstance(raw_existing, list):
            existing_clips = [c for c in raw_existing if isinstance(c, dict)]
    used_relpaths = {str(c.get("relative_path") or "") for c in existing_clips}

    clips: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    duration_by_index: dict[int, float | None] = {}
    exclusions: dict[int, str] = {}

    if filter_extreme_durations:
        filter_durations: list[float | None] = []
        for index, file_path_str in enumerate(file_paths):
            file_path = Path(str(file_path_str or "").strip()).expanduser().resolve()
            duration_sec: float | None = None
            if file_path.is_file() and file_path.suffix.lower() in ALLOWED_REFERENCE_VOICE_SUFFIXES:
                duration_sec = _probe_audio_duration_sec(file_path)
                duration_by_index[index] = duration_sec
            filter_durations.append(duration_sec)
        exclusions = _duration_filter_exclusions(filter_durations)

    for index, file_path_str in enumerate(file_paths):
        file_path = Path(str(file_path_str or "").strip()).expanduser().resolve()
        if not file_path.is_file():
            skipped.append({"filename": file_path.name, "path": str(file_path), "reason": "file_not_found"})
            continue
        suffix = file_path.suffix.lower()
        if suffix not in ALLOWED_REFERENCE_VOICE_SUFFIXES:
            skipped.append({"filename": file_path.name, "path": str(file_path), "reason": "unsupported_format"})
            continue
        if index in exclusions:
            skipped.append(
                {
                    "filename": file_path.name,
                    "path": str(file_path),
                    "reason": exclusions[index],
                    "duration_sec": duration_by_index.get(index),
                }
            )
            continue

        store_suffix = _stored_suffix(suffix)
        relative_path = f"{file_path.stem}{store_suffix}"
        target = files_dir / relative_path
        if target.exists() or relative_path in used_relpaths:
            stem = file_path.stem
            counter = 1
            while target.exists() or relative_path in used_relpaths:
                relative_path = f"{stem}_{counter}{store_suffix}"
                target = files_dir / relative_path
                counter += 1

        shutil.copy2(file_path, target)
        used_relpaths.add(relative_path)
        duration_sec = duration_by_index.get(index) if filter_extreme_durations else _probe_audio_duration_sec(target)
        clip_id = _clip_id(relative_path)
        clips.append(
            {
                "id": clip_id,
                "label": file_path.stem,
                "folder": "",
                "filename": target.name,
                "relative_path": relative_path,
                "source_path": str(target),
                "original_path": str(file_path),
                "extension": store_suffix,
                "duration_sec": round(duration_sec, 3) if duration_sec is not None else None,
            }
        )

    if not clips:
        if existing_manifest is None:
            shutil.rmtree(target_dir, ignore_errors=True)
        raise UiError(400, "No supported audio files found in selection", "errors.noAudio")

    all_clips = existing_clips + clips

    if existing_manifest is not None:
        label = str(existing_manifest.get("label") or "테스트 음원")
        created_at = existing_manifest.get("created_at") or _now_iso()
        source_path = str(existing_manifest.get("source_path") or "")
    else:
        resolved_parents = {Path(fp).resolve().parent for fp in file_paths if Path(fp).is_file()}
        label = next(iter(resolved_parents)).name if len(resolved_parents) == 1 else f"파일 {len(clips)}개"
        created_at = _now_iso()
        source_path = str(next(iter(resolved_parents), Path()))

    manifest = {
        "schema_version": VOICE_SOURCE_SET_SCHEMA_VERSION,
        "id": normalized_id,
        "label": label,
        "source_path": source_path,
        "created_at": created_at,
        "updated_at": _now_iso(),
        "skipped_count": len(skipped),
        "skipped": skipped[:200],
        "imported_count": len(clips),
        "filtered_count": len(exclusions),
        "filtered_duration_sec": round(
            sum(duration_by_index.get(index) or 0.0 for index in exclusions),
            3,
        ),
        "clips": all_clips,
    }
    write_json(target_dir / "manifest.json", manifest)
    return manifest


def add_library_voices_to_pool(source_set_id: str, voice_ids: list[str]) -> dict[str, Any]:
    """Copy already-validated library voice clips into the test pool,
    labelled by their library display name. Mirrors the append behaviour of
    import_voice_source_files but sources from the managed voice library."""
    if not voice_ids:
        raise UiError(400, "No voices provided", "errors.noVoices")

    library_index = {str(item["id"]): item for item in list_voice_library_items()}

    existing_manifest = _load_source_set(source_set_id) if _manifest_path(source_set_id).is_file() else None
    normalized_id = str(existing_manifest.get("id") or source_set_id) if existing_manifest else _slugify(source_set_id, "voice-source")
    target_dir = _safe_child_path(VOICE_SOURCE_SETS_DIR, normalized_id)
    files_dir = target_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    existing_clips: list[dict[str, Any]] = []
    if existing_manifest is not None:
        raw_existing = existing_manifest.get("clips")
        if isinstance(raw_existing, list):
            existing_clips = [c for c in raw_existing if isinstance(c, dict)]
    used_relpaths = {str(c.get("relative_path") or "") for c in existing_clips}

    clips: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for voice_id in voice_ids:
        item = library_index.get(str(voice_id))
        if item is None:
            skipped.append({"voice_id": voice_id, "reason": "not_found"})
            continue
        try:
            resolved_asset = resolve_reference_voice_asset(f"voice:{voice_id}")
        except HTTPException:
            skipped.append({"voice_id": voice_id, "reason": "file_unavailable"})
            continue
        for clip_index, clip in enumerate(resolved_asset["reference_clips"], start=1):
            source = Path(str(clip["path"]))
            suffix = _stored_suffix(source.suffix.lower())
            relative_path = f"{voice_id}_{clip_index:03d}{suffix}"
            target = files_dir / relative_path
            counter = 1
            while target.exists() or relative_path in used_relpaths:
                relative_path = f"{voice_id}_{clip_index:03d}_{counter}{suffix}"
                target = files_dir / relative_path
                counter += 1

            shutil.copy2(source, target)
            used_relpaths.add(relative_path)
            clips.append(
                {
                    "id": _clip_id(relative_path),
                    "label": f"{str(item.get('display_name') or voice_id)} · {clip_index}",
                    "folder": str(item.get("display_name") or voice_id),
                    "filename": target.name,
                    "relative_path": relative_path,
                    "source_path": str(target),
                    "original_path": str(source),
                    "extension": suffix,
                    "duration_sec": round(int(clip["duration_ms"]) / 1000, 3),
                }
            )

    if not clips:
        if existing_manifest is None:
            shutil.rmtree(target_dir, ignore_errors=True)
        raise UiError(400, "No library voices could be added", "errors.addVoices")

    all_clips = existing_clips + clips
    label = str(existing_manifest.get("label") or "테스트 음원") if existing_manifest else "테스트 음원"
    created_at = (existing_manifest.get("created_at") if existing_manifest else None) or _now_iso()
    source_path = str(existing_manifest.get("source_path") or "") if existing_manifest else ""

    manifest = {
        "schema_version": VOICE_SOURCE_SET_SCHEMA_VERSION,
        "id": normalized_id,
        "label": label,
        "source_path": source_path,
        "created_at": created_at,
        "updated_at": _now_iso(),
        "skipped_count": len(skipped),
        "skipped": skipped[:200],
        "clips": all_clips,
    }
    write_json(target_dir / "manifest.json", manifest)
    return manifest


def delete_voice_source_clips(source_set_id: str, clip_ids: list[str]) -> dict[str, Any]:
    manifest = _load_source_set(source_set_id)
    ids = {str(clip_id) for clip_id in clip_ids if clip_id}
    if not ids:
        raise HTTPException(status_code=400, detail="No clip ids provided")

    raw = manifest.get("clips")
    clips = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
    kept = [clip for clip in clips if str(clip.get("id")) not in ids]
    removed = [clip for clip in clips if str(clip.get("id")) in ids]

    files_dir = _safe_child_path(VOICE_SOURCE_SETS_DIR, source_set_id) / "files"
    for clip in removed:
        relative_path = str(clip.get("relative_path") or "")
        if not relative_path:
            continue
        try:
            target = _safe_child_path(files_dir, relative_path)
        except HTTPException:
            continue
        if target.is_file():
            try:
                target.unlink()
            except OSError:
                pass

    manifest["clips"] = kept
    manifest["updated_at"] = _now_iso()
    write_json(_safe_child_path(VOICE_SOURCE_SETS_DIR, source_set_id) / "manifest.json", manifest)
    return manifest


def reorder_voice_source_clips(source_set_id: str, clip_ids: list[str]) -> dict[str, Any]:
    manifest = _load_source_set(source_set_id)
    raw = manifest.get("clips")
    clips = [clip for clip in raw if isinstance(clip, dict)] if isinstance(raw, list) else []
    existing = {
        str(clip.get("id")): clip
        for clip in clips
        if str(clip.get("id") or "").strip()
    }
    normalized_ids = [str(clip_id) for clip_id in clip_ids]
    if len(normalized_ids) != len(existing) or set(normalized_ids) != set(existing):
        raise HTTPException(status_code=400, detail="Clip order must contain every clip id exactly once")

    manifest["clips"] = [existing[clip_id] for clip_id in normalized_ids]
    manifest["updated_at"] = _now_iso()
    write_json(_safe_child_path(VOICE_SOURCE_SETS_DIR, source_set_id) / "manifest.json", manifest)
    return manifest


def get_voice_source_audio_path(source_set_id: str, relative_path: str) -> Path:
    _load_source_set(source_set_id)
    path = _safe_child_path(VOICE_SOURCE_SETS_DIR / source_set_id / "files", relative_path)
    if not path.is_file():
        raise UiError(404, "Voice source audio not found", "errors.sourceAudio")
    return path


def get_voice_test_run_audio_path(run_id: str, relative_path: str) -> Path:
    path = _safe_child_path(VOICE_TEST_RUNS_DIR / run_id / "outputs", relative_path)
    if not path.is_file():
        raise UiError(404, "Voice test audio not found", "errors.testAudio")
    return path


def stream_voice_test_run(
    *,
    source_set_id: str,
    clip_ids: list[str],
    texts: list[str],
    tts_settings: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    source_set = _load_source_set(source_set_id)
    requested_clip_ids = [str(clip_id) for clip_id in clip_ids if str(clip_id).strip()]
    if not requested_clip_ids:
        raise UiError(400, "At least one reference clip is required", "errors.requireClip")
    if len(set(requested_clip_ids)) != len(requested_clip_ids):
        raise HTTPException(status_code=400, detail="Reference clip ids must be unique")

    clips_by_id = {
        str(clip.get("id")): clip
        for clip in source_set.get("clips", [])
        if isinstance(clip, dict) and clip.get("id")
    }
    missing_clip_ids = [clip_id for clip_id in requested_clip_ids if clip_id not in clips_by_id]
    if missing_clip_ids:
        raise HTTPException(status_code=400, detail=f"Unknown reference clip ids: {', '.join(missing_clip_ids)}")
    requested_clip_id_set = set(requested_clip_ids)
    selected_clips = [
        clip
        for clip in source_set["clips"]
        if isinstance(clip, dict) and str(clip.get("id")) in requested_clip_id_set
    ]
    normalized_texts = [str(text or "").strip() for text in texts if str(text or "").strip()]
    if not normalized_texts:
        raise UiError(400, "At least one test text is required", "errors.testText")

    reference_paths: list[str] = []
    raw_reference_seconds = 0.0
    for clip in selected_clips:
        clip_id = str(clip["id"])
        ref_audio = str(clip.get("source_path") or "").strip()
        if not ref_audio:
            raise UiError(400, f"Reference clip has no source audio: {clip_id}", "errors.missingSource", clip_id)
        ref_path = Path(ref_audio)
        if not ref_path.is_file():
            raise UiError(400, f"Reference clip audio is missing: {clip_id}", "errors.missingClip", clip_id)
        reference_paths.append(str(ref_path))
        duration_sec = clip.get("duration_sec")
        if duration_sec is None:
            duration_sec = _probe_audio_duration_sec(ref_path)
        if duration_sec is not None:
            raw_reference_seconds += float(duration_sec)

    generation_settings = normalize_generation_settings_snapshot(tts_settings)
    max_ref_seconds = float(generation_settings["max_ref_seconds"])

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + f"_{uuid.uuid4().hex[:8]}"
    run_dir = _safe_child_path(VOICE_TEST_RUNS_DIR, run_id)
    outputs_dir = run_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    cleanup_old_voice_test_runs()
    total = len(normalized_texts)
    results: list[dict[str, Any]] = []
    manifest: dict[str, Any] = {
        "schema_version": VOICE_TEST_RUN_SCHEMA_VERSION,
        "id": run_id,
        "source_set_id": source_set_id,
        "created_at": _now_iso(),
        "texts": normalized_texts,
        "selected_clips": selected_clips,
        "raw_reference_seconds": round(raw_reference_seconds, 3),
        "effective_reference_seconds": round(min(raw_reference_seconds, max_ref_seconds), 3),
        "max_ref_seconds": max_ref_seconds,
        "generation_settings": generation_settings,
        "results": results,
    }
    write_json(run_dir / "manifest.json", manifest)

    yield {"type": "job", "job_id": run_id}
    yield {"type": "started", "total": total}

    selected_items: list[dict[str, Any]] = []
    item_meta_by_segment_no: dict[int, dict[str, Any]] = {}
    raw_voice_map: dict[str, dict[str, Any]] = {
        REFERENCE_SET_SPEAKER_KEY: {
            "speaker_key": REFERENCE_SET_SPEAKER_KEY,
            "name": str(source_set.get("label") or "테스트 레퍼런스 묶음"),
            "ref_wavs": reference_paths,
        }
    }

    segment_no = 1
    for text_index, text in enumerate(normalized_texts):
        item = {
            "segment_no": segment_no,
            "segment_uid": f"voice_test_{run_id}_{segment_no:06d}",
            "content_kind": "text",
            "text_kind": "body",
            "text": text,
            "tts_text": text,
            "speaker": REFERENCE_SET_SPEAKER_KEY,
            "skip_tts": False,
        }
        selected_items.append(item)
        item_meta_by_segment_no[segment_no] = {
            "text_index": text_index,
            "text": text,
            "worker_index": len(selected_items),
        }
        segment_no += 1

    requested_worker_count = max(1, min(4, int(tts_settings.get("irodori_worker_count", 1) or 1)))
    _, normalized_worker_count = plan_synthesis_batches(selected_items, generation_settings["checkpoint"], requested_worker_count)
    manifest["requested_worker_count"] = requested_worker_count
    manifest["normalized_worker_count"] = normalized_worker_count
    write_json(run_dir / "manifest.json", manifest)

    cancel_flag_path = run_dir / "cancel.requested"
    worker_payload, normalized_precision_mode = build_synthesis_worker_payload(
        run_dir=run_dir,
        selected=selected_items,
        raw_voice_map=raw_voice_map,
        checkpoint=str(generation_settings["checkpoint"]),
        num_steps=int(generation_settings["num_steps"]),
        precision_mode=str(tts_settings.get("precision_mode") or "bf16"),
        same_speaker_pause_ms=0,
        paragraph_break_pause_ms=0,
        speaker_change_pause_ms=0,
        seed_base=int(tts_settings.get("seed_base", 424242)),
        max_ref_seconds=max_ref_seconds,
        ref_normalize_db=float(tts_settings.get("ref_normalize_db", -16.0)),
        cfg_guidance_mode=str(tts_settings.get("cfg_guidance_mode") or "independent"),
        cfg_scale_speaker=float(tts_settings.get("cfg_scale_speaker", 5.0)),
        truncation_factor=tts_settings.get("truncation_factor"),
        rescale_k=tts_settings.get("rescale_k"),
        rescale_sigma=tts_settings.get("rescale_sigma"),
        cancel_flag_path=cancel_flag_path,
    )
    manifest["precision_mode"] = normalized_precision_mode
    write_json(run_dir / "manifest.json", manifest)

    lock_acquired = acquire_tts_generation_slot(blocking=False)
    if not lock_acquired:
        raise UiError(409, "Another TTS generation job is already running", "errors.busy")
    try:
        worker_result = yield from iter_tts_worker_events(
            worker_count=requested_worker_count,
            base_payload=worker_payload,
            items=selected_items,
            cancel_flag_path=cancel_flag_path,
        )
    finally:
        release_tts_generation_slot()

    completed_segment_nos = {
        int(segment_no) for segment_no in worker_result.get("completed_segment_nos", [])
    }
    generated_outputs = normalize_worker_output_paths(worker_result.get("output_wavs_by_segment_no"))
    for segment_no in sorted(completed_segment_nos):
        meta = item_meta_by_segment_no.get(segment_no)
        if not meta:
            continue
        source_audio = generated_outputs.get(segment_no)
        if source_audio is None:
            raise HTTPException(status_code=500, detail=f"Voice test worker did not report output path: {segment_no}")
        if not source_audio.is_file():
            raise HTTPException(status_code=500, detail=f"Voice test sample audio was not created: {segment_no}")
        duration_sec = _probe_audio_duration_sec(source_audio)
        text_index = int(meta["text_index"])
        output_relative = f"text_{text_index + 1:02d}.wav"
        output_path = _safe_child_path(outputs_dir, output_relative)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_audio, output_path)
        results.append(
            {
                "text_index": text_index,
                "text": str(meta["text"]),
                "audio_path": output_relative,
                "seed_base": int(tts_settings.get("seed_base", 424242)) + meta["worker_index"] - 1,
                "generated_at": _now_iso(),
                "duration_sec": round(duration_sec, 3) if duration_sec is not None else None,
            }
        )
    write_json(run_dir / "manifest.json", manifest)

    manifest["completed_at"] = _now_iso()
    write_json(run_dir / "manifest.json", manifest)
    yield {"type": "complete", "result": manifest}
