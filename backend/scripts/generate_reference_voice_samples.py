from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.tts_generation_settings_service import DEFAULT_CHECKPOINT
from app.services.tts_model_service import resolve_num_steps
from app.services.tts_run_service import acquire_tts_generation_slot, release_tts_generation_slot
from app.services.tts_runtime_service import PARALLEL_WORKER_MANAGER, normalize_worker_output_paths
from app.services.tts_worker_payload_service import build_synthesis_worker_payload


AUDIO_SUFFIXES = {".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"}


def _load_texts(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    values = payload.get("texts") if isinstance(payload, dict) else payload
    if not isinstance(values, list):
        raise SystemExit(f"texts JSON must be a list or contain a 'texts' list: {path}")
    texts = [str(value or "").strip() for value in values if str(value or "").strip()]
    if not texts:
        raise SystemExit(f"no non-empty texts found: {path}")
    return texts


def _reference_paths(directory: Path) -> list[Path]:
    paths = sorted(
        (path.resolve() for path in directory.iterdir() if path.is_file() and path.suffix.lower() in AUDIO_SUFFIXES),
        key=lambda path: path.name.casefold(),
    )
    if not paths:
        raise SystemExit(f"no reference audio found: {directory}")
    return paths


def _wav_duration_sec(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as wav_file:
            rate = wav_file.getframerate()
            return None if rate <= 0 else wav_file.getnframes() / float(rate)
    except (OSError, EOFError, wave.Error):
        return None


def synthesize(args: argparse.Namespace) -> dict[str, Any]:
    texts_path = Path(args.texts_json).expanduser().resolve()
    reference_dir = Path(args.reference_dir).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    texts = _load_texts(texts_path)
    references = _reference_paths(reference_dir)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{uuid.uuid4().hex[:8]}"
    job_root = Path(args.job_root).expanduser().resolve() if args.job_root else Path(tempfile.gettempdir()) / "voice_texture_generation"
    run_dir = job_root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    items = [
        {
            "segment_no": index,
            "segment_uid": f"reference_voice_test_{run_id}_{index:06d}",
            "content_kind": "text",
            "text_kind": "body",
            "text": text,
            "tts_text": text,
            "speaker": "reference",
            "skip_tts": False,
        }
        for index, text in enumerate(texts, start=1)
    ]
    settings = {
        "num_steps": int(args.num_steps),
        "seed_base": int(args.seed),
        "precision_mode": str(args.precision),
        "max_ref_seconds": float(args.max_ref_seconds),
        "ref_normalize_db": float(args.ref_normalize_db),
        "cfg_guidance_mode": str(args.cfg_guidance_mode),
        "cfg_scale_speaker": float(args.cfg_scale_speaker),
        "truncation_factor": args.truncation_factor,
        "rescale_k": args.rescale_k,
        "rescale_sigma": args.rescale_sigma,
    }
    payload, normalized_precision = build_synthesis_worker_payload(
        run_dir=run_dir,
        selected=items,
        raw_voice_map={
            "reference": {
                "speaker_key": "reference",
                "name": reference_dir.name,
                "ref_wavs": [str(path) for path in references],
            }
        },
        num_steps=settings["num_steps"],
        precision_mode=settings["precision_mode"],
        same_speaker_pause_ms=0,
        paragraph_break_pause_ms=0,
        speaker_change_pause_ms=0,
        seed_base=settings["seed_base"],
        max_ref_seconds=settings["max_ref_seconds"],
        ref_normalize_db=settings["ref_normalize_db"],
        cfg_guidance_mode=settings["cfg_guidance_mode"],
        cfg_scale_speaker=settings["cfg_scale_speaker"],
        truncation_factor=settings["truncation_factor"],
        rescale_k=settings["rescale_k"],
        rescale_sigma=settings["rescale_sigma"],
        cancel_flag_path=run_dir / "cancel.requested",
    )

    if not acquire_tts_generation_slot(blocking=False):
        raise SystemExit("another TTS generation job is already running")
    worker_result: dict[str, Any] | None = None
    try:
        for event in PARALLEL_WORKER_MANAGER.iter_synthesize_segments(
            worker_count=1,
            base_payload=payload,
            items=items,
            cancel_flag_path=run_dir / "cancel.requested",
        ):
            if args.verbose:
                print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)
            if event.get("type") == "progress":
                print(
                    f"generated {event.get('current', '?')}/{event.get('total', len(items))}",
                    file=sys.stderr,
                    flush=True,
                )
            elif event.get("type") == "worker_result" and isinstance(event.get("result"), dict):
                worker_result = event["result"]
    finally:
        release_tts_generation_slot()
        PARALLEL_WORKER_MANAGER.shutdown()

    if worker_result is None:
        raise SystemExit("TTS worker completed without a result")

    outputs = normalize_worker_output_paths(worker_result.get("output_wavs_by_segment_no"))
    output_rows: list[dict[str, Any]] = []
    for index, text in enumerate(texts, start=1):
        generated_path = outputs.get(index)
        if generated_path is None or not generated_path.is_file():
            raise SystemExit(f"missing generated output for text {index}")
        output_path = output_dir / f"text_{index:02d}.wav"
        shutil.copy2(generated_path, output_path)
        output_rows.append(
            {
                "text_index": index,
                "text": text,
                "seed": settings["seed_base"] + index - 1,
                "audio": str(output_path),
                "duration_sec": _wav_duration_sec(output_path),
            }
        )

    manifest = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "texts_json": str(texts_path),
        "reference_dir": str(reference_dir),
        "references": [str(path) for path in references],
        "settings": {**settings, "precision_mode": normalized_precision},
        "job_dir": str(run_dir),
        "outputs": output_rows,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = {"output_dir": str(output_dir), "manifest": str(manifest_path), "audio_count": len(output_rows)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate a batch of Irodori-TTS samples from an external reference directory.")
    parser.add_argument("--texts-json", required=True)
    parser.add_argument("--reference-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--job-root")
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
