from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import LOCAL_REFERENCE_CACHE_DIR
from .reference_voice_service import VOICE_LIBRARY_DIR, resolve_reference_voice_asset
from .segment_identity_service import build_segment_uid
from .tts_generation_settings_service import DEFAULT_CHECKPOINT, normalize_max_ref_seconds, optional_float
from .tts_model_service import reference_runtime_fingerprint, resolve_num_steps
from ..utils.files import write_text_atomic
from ..utils.jsonl import write_jsonl


def _stat_fingerprint(path: Path) -> str:
    stat = path.stat()
    payload = f"{path}\0{stat.st_size}\0{stat.st_mtime_ns}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_labels_tsv(path: Path, items: list[dict[str, Any]]) -> None:
    lines = ["segment_no\tspeaker"]
    for item in items:
        if bool(item.get("skip_tts", False)):
            continue
        segment_no = int(item["segment_no"])
        speaker = item.get("speaker")
        if not speaker:
            raise UiError(400, f"Speaker missing for segment {segment_no}", "errors.speaker", segment_no)
        lines.append(f"{segment_no}\t{speaker}")
    write_text_atomic(path, "\n".join(lines) + "\n", encoding="utf-8")


def build_runtime_voice_map(
    *,
    raw_voice_map: dict[str, Any],
    output_path: Path,
    checkpoint: str,
    codec_precision: str,
    max_ref_seconds: float,
    ref_normalize_db: float,
) -> Path:
    runtime_map: dict[str, dict[str, Any]] = {}
    for speaker_key, entry in raw_voice_map.items():
        if not isinstance(entry, dict):
            continue
        ref_audio = str(entry.get("ref_audio") or "").strip()
        if ref_audio:
            resolved_asset = resolve_reference_voice_asset(ref_audio)
        else:
            raw_ref_wavs = entry.get("ref_wavs")
            if not isinstance(raw_ref_wavs, list) or not raw_ref_wavs:
                raise UiError(
                    400,
                    f"Reference clips missing for speaker '{speaker_key}'",
                    "errors.referenceClips",
                    speaker_key,
                )
            resolved_paths = [Path(str(path)).expanduser().resolve() for path in raw_ref_wavs]
            if any(not path.is_file() for path in resolved_paths):
                missing = next(path for path in resolved_paths if not path.is_file())
                raise UiError(
                    400,
                    f"Reference audio not found for speaker '{speaker_key}': {missing}",
                    "errors.referenceMissing",
                    speaker_key,
                    missing,
                )
            clip_payloads = []
            for index, path in enumerate(resolved_paths):
                digest = _stat_fingerprint(path)
                clip_payloads.append(
                    {
                        "clip_uid": f"external_{index:04d}_{digest[:12]}",
                        "path": str(path),
                        "content_sha256": digest,
                        "duration_ms": None,
                    }
                )
            asset_serialized = json.dumps(
                [{"content_sha256": clip["content_sha256"], "order": index} for index, clip in enumerate(clip_payloads)],
                sort_keys=True,
                separators=(",", ":"),
            )
            resolved_asset = {
                "voice_key": str(entry.get("voice_key") or speaker_key),
                "ref_audio": None,
                "display_name": str(entry.get("name") or speaker_key),
                "asset_revision": 1,
                "asset_fingerprint": hashlib.sha256(asset_serialized.encode("utf-8")).hexdigest(),
                "reference_clips": clip_payloads,
                "ref_wavs": [str(path) for path in resolved_paths],
                "raw_reference_seconds": None,
            }

        ref_wavs = [str(Path(path).resolve()) for path in resolved_asset["ref_wavs"]]
        if not ref_wavs:
            raise UiError(400, f"Reference clips missing for speaker '{speaker_key}'", "errors.referenceClips", speaker_key)

        runtime_fingerprint = reference_runtime_fingerprint(
            resolved_asset["asset_fingerprint"], checkpoint, codec_precision, max_ref_seconds, ref_normalize_db,
        )

        resolved_entry = {
            **entry,
            **resolved_asset,
            "ref_wavs": ref_wavs,
            "runtime_fingerprint": runtime_fingerprint,
        }
        runtime_map[str(speaker_key)] = resolved_entry
        entry.update(resolved_entry)

    write_text_atomic(
        output_path,
        json.dumps(runtime_map, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return output_path


def build_synthesis_worker_payload(
    *,
    run_dir: Path,
    selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    checkpoint: str = DEFAULT_CHECKPOINT,
    num_steps: int | None,
    precision_mode: str,
    same_speaker_pause_ms: int,
    paragraph_break_pause_ms: int,
    speaker_change_pause_ms: int,
    seed_base: int,
    max_ref_seconds: float,
    ref_normalize_db: float,
    cfg_guidance_mode: str,
    cfg_scale_speaker: float,
    truncation_factor: float | None,
    rescale_k: float | None,
    rescale_sigma: float | None,
    cancel_flag_path: Path | None = None,
) -> tuple[dict[str, Any], str]:
    num_steps = resolve_num_steps(checkpoint, num_steps)
    normalized_max_ref_seconds = normalize_max_ref_seconds(max_ref_seconds)
    segments_jsonl = run_dir / "segments.jsonl"
    labels_tsv = run_dir / "speaker_labels.tsv"
    write_jsonl(
        segments_jsonl,
        [
            {
                "segment_no": int(item["segment_no"]),
                "segment_uid": str(item.get("segment_uid") or build_segment_uid(item)),
                "content_kind": item.get("content_kind"),
                "text_kind": item.get("text_kind"),
                "text": item["text"],
                "tts_text": item.get("tts_text"),
                **({"inline_tag": item["inline_tag"]} if "inline_tag" in item else {}),
                "skip_tts": bool(item.get("skip_tts", False)),
                "pause_ms": item.get("pause_ms"),
                "lead_in_ms": int(item.get("lead_in_ms") or 0),
            }
            for item in selected
        ],
    )
    write_labels_tsv(labels_tsv, selected)

    if precision_mode != "bf16":
        raise HTTPException(status_code=400, detail="Irodori synthesis requires bf16")
    runtime_voice_map_path = build_runtime_voice_map(
        raw_voice_map=raw_voice_map,
        output_path=run_dir / "runtime_voice_map.json",
        checkpoint=checkpoint,
        codec_precision=precision_mode,
        max_ref_seconds=normalized_max_ref_seconds,
        ref_normalize_db=float(ref_normalize_db),
    )

    return (
        {
            "checkpoint": checkpoint,
            "segments": str(segments_jsonl),
            "speaker_labels": str(labels_tsv),
            "voice_map": str(runtime_voice_map_path),
            "reference_cache_dir": str(LOCAL_REFERENCE_CACHE_DIR),
            "output_dir": str(run_dir),
            "num_steps": int(num_steps),
            "seed_base": int(seed_base),
            "same_speaker_pause_ms": int(same_speaker_pause_ms),
            "paragraph_break_pause_ms": int(paragraph_break_pause_ms),
            "speaker_change_pause_ms": int(speaker_change_pause_ms),
            "model_precision": precision_mode,
            "codec_precision": precision_mode,
            "max_ref_seconds": normalized_max_ref_seconds,
            "ref_normalize_db": float(ref_normalize_db),
            "cfg_guidance_mode": str(cfg_guidance_mode or "independent"),
            "cfg_scale_speaker": float(cfg_scale_speaker),
            "truncation_factor": optional_float(truncation_factor),
            "rescale_k": optional_float(rescale_k),
            "rescale_sigma": optional_float(rescale_sigma),
            **({"cancel_flag": str(cancel_flag_path)} if cancel_flag_path is not None else {}),
        },
        precision_mode,
    )
