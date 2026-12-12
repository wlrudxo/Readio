from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.scripts.windows_runtime import register_ffmpeg_dll_directory  # noqa: E402

register_ffmpeg_dll_directory()

from backend.app.config import resolve_irodori_tts_dir  # noqa: E402
from backend.app.services.tts_model_service import get_tts_model, runtime_configuration_key  # noqa: E402

IRODORI_DIR = resolve_irodori_tts_dir()
if str(IRODORI_DIR) not in sys.path:
    sys.path.insert(0, str(IRODORI_DIR))

from synthesize_segments_sample import (  # noqa: E402
    segment_request,
    build_runtime,
    prepare_ref_latent,
    save_wav,
)
from irodori_tts.inference_runtime import clear_cached_runtime  # noqa: E402


_RUNTIME = None
_RUNTIME_KEY: tuple | None = None
WORKER_PROTOCOL_VERSION = 3


def _payload_value(payload: dict[str, Any], key: str, default: Any) -> Any:
    value = payload.get(key)
    return default if value is None else value


def _emit(payload: dict[str, Any]) -> None:
    target = sys.__stdout__
    target.write(json.dumps(payload, ensure_ascii=False) + "\n")
    target.flush()


def _build_args(payload: dict[str, Any]):
    class Args:
        pass

    args = Args()
    args.checkpoint = payload["checkpoint"]
    args.num_steps = int(payload["num_steps"])
    args.seed_base = int(_payload_value(payload, "seed_base", 424242))
    args.max_ref_seconds = float(_payload_value(payload, "max_ref_seconds", 120.0))
    args.ref_normalize_db = float(_payload_value(payload, "ref_normalize_db", -16.0))
    args.cfg_guidance_mode = str(payload.get("cfg_guidance_mode") or "independent")
    args.cfg_scale_speaker = float(
        payload.get("cfg_scale_speaker") if payload.get("cfg_scale_speaker") is not None else 5.0
    )
    args.truncation_factor = payload.get("truncation_factor")
    args.rescale_k = payload.get("rescale_k")
    args.rescale_sigma = payload.get("rescale_sigma")
    return args


def _get_runtime(payload: dict[str, Any]):
    global _RUNTIME, _RUNTIME_KEY
    runtime_key = runtime_configuration_key(payload)
    if _RUNTIME is None or _RUNTIME_KEY != runtime_key:
        # Upstream otherwise loads the new model before unloading the old one.
        # Release cached tensors first, including on a failed replacement load.
        _RUNTIME = None
        _RUNTIME_KEY = None
        clear_cached_runtime()
        _RUNTIME = build_runtime(_build_args(payload))
        expected_flow = get_tts_model(payload["checkpoint"])["flowParameterization"]
        if _RUNTIME.model_cfg.flow_parameterization != expected_flow:
            clear_cached_runtime()
            _RUNTIME = None
            raise ValueError(f"TTS model flow does not match catalog: {expected_flow}")
        _RUNTIME_KEY = runtime_key
    return _RUNTIME


def _segment_request(runtime, args, segment: dict[str, Any], cache_dir: Path) -> tuple[dict[str, Any], Any]:
    """Resolve one segment's reference latent and sampling request."""
    item = dict(segment["item"])
    output_wav = Path(str(segment["output_wav"])).resolve()
    speaker = str(item.get("speaker") or "")
    text = item["tts_text"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Synthesis requires non-empty composed tts_text")
    reference_cache_key = str(segment["reference_cache_key"])

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    ref_latent = prepare_ref_latent(
        runtime, speaker=speaker, ref_wavs=segment["ref_wavs"], cache_key=reference_cache_key,
        cache_dir=cache_dir, max_ref_seconds=args.max_ref_seconds, ref_normalize_db=args.ref_normalize_db,
    )
    seed = int(_payload_value(segment, "seed", args.seed_base))
    request = segment_request(args, text, ref_latent, seed, item.get("inline_tag"))
    meta = {
        "segment_no": int(item["segment_no"]),
        "speaker": speaker,
        "output_wav": output_wav,
        "reference_cache_key": reference_cache_key,
    }
    return meta, request


def _segment_result(args, runtime, meta: dict[str, Any], saved: Path, stage_timings: dict[str, Any]) -> dict[str, Any]:
    return {
        "segment_no": meta["segment_no"],
        "checkpoint": args.checkpoint,
        "num_steps": args.num_steps,
        "flow_parameterization": runtime.model_cfg.flow_parameterization,
        "stage_timings": stage_timings,
        "speaker": meta["speaker"],
        "output_wav": str(saved),
        "reference_cache_key": meta["reference_cache_key"],
    }


def _synthesize_batch(payload: dict[str, Any]) -> dict[str, Any]:
    captured_stdout = io.StringIO()
    with contextlib.redirect_stdout(captured_stdout):
        args = _build_args(payload)
        runtime = _get_runtime(payload)
        cache_dir = Path(str(payload["cache_dir"])).resolve()
        resolved = [_segment_request(runtime, args, segment, cache_dir) for segment in payload["batch_segments"]]
        outputs = runtime.synthesize_batch([request for _, request in resolved])
        results = [
            _segment_result(args, runtime, meta, save_wav(meta["output_wav"], output.audio.float(), output.sample_rate), dict(output.stage_timings))
            for (meta, _), output in zip(resolved, outputs, strict=True)
        ]
    return {"results": results, "captured_stdout_tail": captured_stdout.getvalue()[-1200:]}


def _configure_runtime(payload: dict[str, Any]) -> dict[str, Any]:
    captured_stdout = io.StringIO()
    started_at = time.perf_counter()
    with contextlib.redirect_stdout(captured_stdout):
        runtime = _get_runtime(payload)
    return {
        "configured": True,
        "checkpoint": payload["checkpoint"],
        "flow_parameterization": runtime.model_cfg.flow_parameterization,
        "elapsed_sec": time.perf_counter() - started_at,
        "captured_stdout_tail": captured_stdout.getvalue()[-1200:],
    }


def _validate_protocol(request: dict[str, Any], command: str) -> None:
    if command in {"status", "shutdown"}:
        return
    schema_version = request.get("schema_version")
    if schema_version != WORKER_PROTOCOL_VERSION:
        raise ValueError(
            f"unsupported worker schema_version: {schema_version!r}; expected {WORKER_PROTOCOL_VERSION}"
        )


def main() -> None:
    _emit({"type": "ready", "pid": os.getpid(), "schema_version": WORKER_PROTOCOL_VERSION})
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        request: dict[str, Any] | None = None
        try:
            request = json.loads(line)
            command = str(request.get("command") or "")
            request_id = str(request.get("request_id") or "")
            payload = request.get("payload") or {}
            _validate_protocol(request, command)
            if command == "status":
                _emit({"type": "status", "ok": True, "request_id": request_id})
                continue
            if command == "shutdown":
                _emit({"type": "shutdown", "ok": True, "request_id": request_id})
                return
            if command == "configure":
                _emit(
                    {
                        "type": "result",
                        "request_id": request_id,
                        "ok": True,
                        "result": _configure_runtime(payload),
                    }
                )
                continue
            if command == "synthesize_batch":
                started_at = time.perf_counter()
                result = _synthesize_batch(payload)
                result["elapsed_sec"] = time.perf_counter() - started_at
                _emit({"type": "result", "request_id": request_id, "ok": True, "result": result})
                continue
            raise ValueError(f"unsupported command: {command}")
        except Exception as exc:  # pragma: no cover - prototype diagnostics
            _emit(
                {
                    "type": "result",
                    "request_id": request.get("request_id") if isinstance(request, dict) else "",
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )


if __name__ == "__main__":
    main()
