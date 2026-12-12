#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.scripts.windows_runtime import register_ffmpeg_dll_directory  # noqa: E402

register_ffmpeg_dll_directory()

from backend.app.config import resolve_irodori_tts_dir  # noqa: E402
from backend.app.services.tts_generation_settings_service import DEFAULT_CHECKPOINT, normalize_max_ref_seconds  # noqa: E402

IRODORI_DIR = resolve_irodori_tts_dir()
if str(IRODORI_DIR) not in sys.path:
    sys.path.insert(0, str(IRODORI_DIR))

from irodori_tts.inference_runtime import (
    RuntimeKey,
    SamplingRequest,
    get_cached_runtime,
    save_wav,
)
from irodori_tts.reference import encode_reference_wavs, max_reference_frames
from backend.app.services.tts_model_service import get_tts_model, reference_runtime_fingerprint, resolve_num_steps
from backend.scripts.irodori_text import annotated_transcript
from backend.scripts.model_downloads import resolve_model_files

DEFAULT_SEGMENTS = None
DEFAULT_SPEAKER_LABELS = None
DEFAULT_VOICE_MAP = None
DEFAULT_OUTPUT_DIR = str(ROOT_DIR / "output" / "sample_multispeaker")
DEFAULT_SAME_SPEAKER_PAUSE_MS = 250
DEFAULT_PARAGRAPH_BREAK_PAUSE_MS = 450
DEFAULT_SPEAKER_CHANGE_PAUSE_MS = 500


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Synthesize a multi-speaker sample from JSONL segments using Irodori-TTS."
    )
    parser.add_argument("--segments", default=DEFAULT_SEGMENTS, required=DEFAULT_SEGMENTS is None)
    parser.add_argument("--speaker-labels", default=DEFAULT_SPEAKER_LABELS)
    parser.add_argument("--voice-map", default=DEFAULT_VOICE_MAP, required=DEFAULT_VOICE_MAP is None)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--num-steps", type=int, default=None)
    parser.add_argument("--checkpoint", default=DEFAULT_CHECKPOINT)
    parser.add_argument("--max-segments", type=int, default=None)
    parser.add_argument("--seed-base", type=int, default=424242)
    parser.add_argument("--same-speaker-pause-ms", type=int, default=DEFAULT_SAME_SPEAKER_PAUSE_MS)
    parser.add_argument("--paragraph-break-pause-ms", type=int, default=DEFAULT_PARAGRAPH_BREAK_PAUSE_MS)
    parser.add_argument("--speaker-change-pause-ms", type=int, default=DEFAULT_SPEAKER_CHANGE_PAUSE_MS)
    parser.add_argument("--max-ref-seconds", type=normalize_max_ref_seconds, default=120.0)
    parser.add_argument("--ref-normalize-db", type=float, default=-16.0)
    parser.add_argument(
        "--cfg-guidance-mode",
        choices=["independent", "alternating"],
        default="independent",
    )
    parser.add_argument("--cfg-scale-speaker", type=float, default=5.0)
    parser.add_argument("--truncation-factor", type=float, default=None)
    parser.add_argument("--rescale-k", type=float, default=None)
    parser.add_argument("--rescale-sigma", type=float, default=None)
    return parser.parse_args()


def load_segments(path: Path) -> list[dict]:
    items: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        item = json.loads(raw)
        if "segment_no" not in item:
            raise ValueError(f"Segment missing required segment_no: {item}")
        if "text" not in item:
            raise ValueError(f"Segment missing required fields: {item}")
        item["segment_no"] = int(item["segment_no"])
        items.append(item)
    return items


def load_speaker_labels(path: Path) -> dict[int, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        return {}
    labels: dict[int, str] = {}
    start_index = 0
    header = lines[0].strip().lower()
    if header == "segment_no\tspeaker":
        start_index = 1
    for raw in lines[start_index:]:
        line = raw.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 2:
            raise ValueError(f"Invalid speaker label line: {raw!r}")
        segment_no, speaker = parts
        labels[int(segment_no)] = speaker
    return labels


def load_voice_map(path: Path) -> dict[str, dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("voice map must be a JSON object.")
    return payload


def build_runtime(args: argparse.Namespace):
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported(including_emulation=False):
        raise RuntimeError("Irodori synthesis requires a CUDA GPU with BF16 support")
    checkpoint_path, codec_path = resolve_model_files(args.checkpoint)
    key = RuntimeKey(
        checkpoint=checkpoint_path, codec_repo=codec_path,
        model_device="cuda", codec_device="cuda", model_precision="bf16", codec_precision="bf16",
    )
    runtime, _ = get_cached_runtime(key)
    return runtime


def segment_request(args, text: str, ref_latent: Path, seed: int, annotation=None):
    rf_settings = {}
    if get_tts_model(args.checkpoint)["flowParameterization"] == "rf_velocity":
        rf_settings = dict(
            cfg_guidance_mode=args.cfg_guidance_mode, cfg_scale_speaker=args.cfg_scale_speaker,
            truncation_factor=args.truncation_factor, rescale_k=args.rescale_k, rescale_sigma=args.rescale_sigma,
        )
    return SamplingRequest(
        text=annotated_transcript(text, annotation), ref_latent=str(ref_latent), max_ref_seconds=args.max_ref_seconds,
        num_steps=resolve_num_steps(args.checkpoint, args.num_steps), seed=seed, **rf_settings,
    )


def prepare_ref_latent(
    runtime,
    *,
    speaker: str,
    ref_wavs: list[str],
    cache_key: str,
    cache_dir: Path,
    max_ref_seconds: float,
    ref_normalize_db: float | None,
) -> Path:
    if len(cache_key) != 64 or any(char not in "0123456789abcdef" for char in cache_key):
        raise ValueError(f"invalid reference cache key for {speaker}: {cache_key!r}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_path = cache_dir / f"{cache_key}.pt"
    if out_path.is_file():
        return out_path
    max_frames = max_reference_frames(max_ref_seconds, runtime.codec)
    with torch.inference_mode():
        latent, _ = encode_reference_wavs(
            runtime.codec, ref_wavs, normalize_db=ref_normalize_db, ensure_max=True,
            max_ref_seconds=max_ref_seconds, max_frames=max_frames,
        )
    ref_latent = latent[0, :max_frames].contiguous()
    temp_path = out_path.with_name(f"{out_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        torch.save(ref_latent, temp_path)
        temp_path.replace(out_path)
    finally:
        temp_path.unlink(missing_ok=True)
    return out_path


def make_pause(sample_rate: int, duration_ms: int) -> torch.Tensor:
    samples = max(0, int(sample_rate * duration_ms / 1000.0))
    return torch.zeros((1, samples), dtype=torch.float32)


def resolve_sample_rate(current_sample_rate: int | None) -> int:
    return int(current_sample_rate) if current_sample_rate is not None else 24000


def main() -> None:
    args = parse_args()
    segments_path = Path(args.segments).resolve()
    speaker_labels_path = (
        Path(args.speaker_labels).resolve() if args.speaker_labels is not None else None
    )
    voice_map_path = Path(args.voice_map).resolve()
    output_dir = Path(args.output_dir).resolve()
    segment_out_dir = output_dir / "segments"
    cache_dir = output_dir / "_cache" / "ref_latents"

    if not segments_path.is_file():
        raise FileNotFoundError(f"segments file not found: {segments_path}")
    if speaker_labels_path is not None and not speaker_labels_path.is_file():
        raise FileNotFoundError(f"speaker labels file not found: {speaker_labels_path}")
    if not voice_map_path.is_file():
        raise FileNotFoundError(f"voice map file not found: {voice_map_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    segment_out_dir.mkdir(parents=True, exist_ok=True)

    segments = load_segments(segments_path)
    speaker_labels = (
        load_speaker_labels(speaker_labels_path) if speaker_labels_path is not None else {}
    )
    voice_map = load_voice_map(voice_map_path)

    if speaker_labels:
        merged_segments: list[dict] = []
        for item in segments:
            segment_no = int(item["segment_no"])
            speaker = speaker_labels.get(segment_no)
            if speaker is None and not bool(item.get("skip_tts", False)):
                raise KeyError(f"speaker label missing for segment_no={segment_no}")
            merged = dict(item)
            if speaker is not None:
                merged["speaker"] = speaker
            merged_segments.append(merged)
        segments = merged_segments

    if args.max_segments is not None:
        if int(args.max_segments) <= 0:
            raise ValueError("--max-segments must be > 0")
        segments = segments[: int(args.max_segments)]

    for item in segments:
        if bool(item.get("skip_tts", False)):
            continue
        if "speaker" not in item:
            raise KeyError(
                "speaker missing in merged segment data. Pass --speaker-labels or include speaker in segments."
            )

    needed_speakers = sorted(
        {str(item["speaker"]) for item in segments if not bool(item.get("skip_tts", False))}
    )
    for speaker in needed_speakers:
        if speaker not in voice_map:
            raise KeyError(f"speaker {speaker!r} missing in voice map")
        ref_wavs = [Path(str(path)) for path in voice_map[speaker]["ref_wavs"]]
        if not ref_wavs:
            raise ValueError(f"reference clips missing for {speaker}")
        for ref_path in ref_wavs:
            if not ref_path.is_file():
                raise FileNotFoundError(f"reference audio not found for {speaker}: {ref_path}")
        if not voice_map[speaker].get("asset_fingerprint"):
            raise ValueError(f"reference asset fingerprint missing for {speaker}")

    overall_t0 = time.perf_counter()
    runtime = build_runtime(args)

    ref_latents: dict[str, Path] = {}
    for speaker in needed_speakers:
        ref_latents[speaker] = prepare_ref_latent(
            runtime,
            speaker=speaker,
            ref_wavs=[str(path) for path in voice_map[speaker]["ref_wavs"]],
            cache_key=reference_runtime_fingerprint(
                voice_map[speaker]["asset_fingerprint"], args.checkpoint, "bf16",
                args.max_ref_seconds, args.ref_normalize_db,
            ),
            cache_dir=cache_dir,
            max_ref_seconds=float(args.max_ref_seconds),
            ref_normalize_db=float(args.ref_normalize_db) if args.ref_normalize_db is not None else None,
        )

    merged_parts: list[torch.Tensor] = []
    sample_rate: int | None = None
    previous_speaker: str | None = None

    for index, item in enumerate(segments, start=1):
        speaker = str(item.get("speaker") or "")
        text = str(item.get("tts_text", item["text"]))
        if not item.get("skip_tts") and not text.strip():
            raise ValueError("Synthesis requires non-empty tts_text")
        raw_text = str(item["text"])
        segment_no = int(item["segment_no"])
        skip_tts = bool(item.get("skip_tts", False))
        forced_pause_ms = item.get("pause_ms")
        seed = int(args.seed_base) + index - 1
        out_wav = segment_out_dir / f"{index:02d}_{segment_no:06d}_{speaker}.wav"

        print()
        print(f"[{index}/{len(segments)}] {speaker} -> {out_wav.name}")
        print(f"text: {raw_text}")
        if text != raw_text:
            print(f"tts_text: {text}")

        if skip_tts:
            pause_ms = int(forced_pause_ms) if forced_pause_ms is not None else int(args.speaker_change_pause_ms)
            merged_parts.append(make_pause(resolve_sample_rate(sample_rate), pause_ms))
            previous_speaker = None
            print(f"Skipped TTS, inserted silence: {pause_ms} ms")
            continue

        result = runtime.synthesize(
            segment_request(args, text, ref_latents[speaker], seed, item.get("inline_tag")),
            log_fn=None,
        )
        # soundfile expects a float dtype it can serialize directly on Windows.
        saved = save_wav(out_wav, result.audio.float(), result.sample_rate)
        print(f"Saved: {saved}")

        audio_array, sr = sf.read(str(saved), dtype="float32", always_2d=True)
        audio = torch.from_numpy(np.asarray(audio_array).T)
        if sample_rate is None:
            sample_rate = int(sr)
        elif sample_rate != int(sr):
            raise ValueError(f"sample rate mismatch: {sample_rate} vs {sr}")

        if previous_speaker is not None:
            pause_ms = int(item.get("lead_in_ms") or 0)
            if pause_ms <= 0:
                pause_ms = (
                    int(args.same_speaker_pause_ms)
                    if previous_speaker == speaker
                    else int(args.speaker_change_pause_ms)
                )
            merged_parts.append(make_pause(sample_rate, pause_ms))
        merged_parts.append(audio)
        previous_speaker = speaker

    if sample_rate is None or not merged_parts:
        raise RuntimeError("no audio generated")

    merged_audio = torch.cat(merged_parts, dim=1)
    merged_path = output_dir / "sample_merged.wav"
    sf.write(str(merged_path), merged_audio.squeeze(0).cpu().numpy(), sample_rate)
    overall_sec = time.perf_counter() - overall_t0
    print()
    print(f"[merge] saved merged sample: {merged_path}")
    print(f"[timing] total_elapsed: {overall_sec:.3f} s")


if __name__ == "__main__":
    main()
