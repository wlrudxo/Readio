from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.tts_generation_settings_service import DEFAULT_CHECKPOINT
from app.services.tts_model_service import resolve_num_steps
from app.services.tts_run_service import acquire_tts_generation_slot, release_tts_generation_slot
from app.services.tts_runtime_service import PARALLEL_WORKER_MANAGER, normalize_worker_output_paths
from app.services.tts_worker_payload_service import build_synthesis_worker_payload


DEFAULT_INPUT = ROOT_DIR / "temp" / "tts_global_rule_audit" / "irodori_raw_representative_review_segments.jsonl"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "temp" / "tts_global_rule_audit" / "representative_audio_raw"


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if line:
                items.append(json.loads(line))
    return items


def _safe_name(value: Any, *, fallback: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value or "").strip()
    ).strip("_")
    return cleaned[:80] or fallback


def _wav_duration_sec(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as wav_file:
            rate = wav_file.getframerate()
            return None if rate <= 0 else wav_file.getnframes() / float(rate)
    except (OSError, EOFError, wave.Error):
        return None


def synthesize(args: argparse.Namespace) -> dict[str, Any]:
    input_path = Path(args.input).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    items = _iter_jsonl(input_path)
    if not items:
        raise SystemExit(f"no rows found: {input_path}")

    voice = str(args.voice or "").strip()
    if not voice:
        raise SystemExit("--voice is required")
    if not voice.startswith("voice:"):
        voice = f"voice:{voice}"

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{uuid.uuid4().hex[:8]}"
    run_dir = ROOT_DIR / "temp" / "tts_global_rule_audit" / "tts_jobs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    normalized_items: list[dict[str, Any]] = []
    for item in items:
        text = str(item.get("tts_text", item.get("text", ""))).strip()
        if not text:
            continue
        normalized_items.append(
            {
                **item,
                "tts_text": text,
                "speaker": "speaker",
                "skip_tts": False,
            }
        )

    base_payload, precision_mode = build_synthesis_worker_payload(
        run_dir=run_dir,
        selected=normalized_items,
        raw_voice_map={
            "speaker": {
                "speaker_key": "speaker",
                "name": voice.removeprefix("voice:"),
                "ref_audio": voice,
            }
        },
        num_steps=int(args.num_steps),
        precision_mode=str(args.precision),
        same_speaker_pause_ms=0,
        paragraph_break_pause_ms=0,
        speaker_change_pause_ms=0,
        seed_base=int(args.seed),
        max_ref_seconds=float(args.max_ref_seconds),
        ref_normalize_db=float(args.ref_normalize_db),
        cfg_guidance_mode=str(args.cfg_guidance_mode),
        cfg_scale_speaker=float(args.cfg_scale_speaker),
        truncation_factor=args.truncation_factor,
        rescale_k=args.rescale_k,
        rescale_sigma=args.rescale_sigma,
        cancel_flag_path=run_dir / "cancel.requested",
    )

    lock_acquired = acquire_tts_generation_slot(blocking=False)
    if not lock_acquired:
        raise SystemExit("another TTS generation job is already running")

    worker_result: dict[str, Any] | None = None
    try:
        for event in PARALLEL_WORKER_MANAGER.iter_synthesize_segments(
            worker_count=int(args.worker_count),
            base_payload=base_payload,
            items=normalized_items,
            cancel_flag_path=run_dir / "cancel.requested",
        ):
            if args.verbose:
                print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)
            if event.get("type") == "worker_result":
                result = event.get("result")
                if isinstance(result, dict):
                    worker_result = result
    finally:
        release_tts_generation_slot()
        PARALLEL_WORKER_MANAGER.shutdown()

    if worker_result is None:
        raise SystemExit("TTS worker completed without a result")

    outputs = normalize_worker_output_paths(worker_result.get("output_wavs_by_segment_no"))
    manifest_rows: list[dict[str, Any]] = []
    by_segment_no = {int(item["segment_no"]): item for item in normalized_items}
    for segment_no, generated_path in sorted(outputs.items()):
        item = by_segment_no.get(segment_no)
        if item is None or not generated_path.is_file():
            continue
        rule_name = _safe_name(item.get("rule_pattern"), fallback=f"segment_{segment_no}")
        out_name = f"{segment_no:02d}_{rule_name}_{_safe_name(item.get('rule_id'), fallback='rule')}.wav"
        out_path = output_dir / out_name
        shutil.copy2(generated_path, out_path)
        manifest_rows.append(
            {
                "segment_no": segment_no,
                "rule_id": item.get("rule_id"),
                "rule_pattern": item.get("rule_pattern"),
                "expected_old_replace": item.get("rule_replace"),
                "text": item.get("text"),
                "audio": str(out_path),
                "duration_sec": _wav_duration_sec(out_path),
            }
        )

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    result = {
        "input": str(input_path),
        "output_dir": str(output_dir),
        "manifest": str(manifest_path),
        "voice": voice,
        "precision_mode": precision_mode,
        "audio_count": len(manifest_rows),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Synthesize raw TTS global-rule review samples.")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--voice", required=True, help="voice:id from the voice library")
    parser.add_argument("--worker-count", type=int, default=1)
    parser.add_argument("--num-steps", type=int, default=resolve_num_steps(DEFAULT_CHECKPOINT, None))
    parser.add_argument("--seed", type=int, default=424242)
    parser.add_argument("--precision", choices=["bf16"], default="bf16")
    parser.add_argument("--max-ref-seconds", type=float, default=120.0)
    parser.add_argument("--ref-normalize-db", type=float, default=-16.0)
    parser.add_argument("--cfg-guidance-mode", default="independent")
    parser.add_argument("--cfg-scale-speaker", type=float, default=5.0)
    parser.add_argument("--truncation-factor", type=float)
    parser.add_argument("--rescale-k", type=float)
    parser.add_argument("--rescale-sigma", type=float)
    parser.add_argument("--verbose", action="store_true")
    return parser


def main() -> None:
    synthesize(build_parser().parse_args())


if __name__ == "__main__":
    main()
