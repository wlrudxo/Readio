"""Shared model catalog; adding a compatible Irodori model needs one catalog entry."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..config import _read_local_config

_CATALOG_PATH = Path(__file__).resolve().parents[3] / "shared" / "tts_models.json"
TTS_MODELS = {model["checkpoint"]: model for model in json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))}
# A PC whose VRAM cannot hold a model's catalog batch lowers it in local_config.json.
for _checkpoint, _batch_size in _read_local_config().get("tts_batch_size_overrides", {}).items():
    if _checkpoint not in TTS_MODELS or int(_batch_size) < 1:
        raise RuntimeError(f"Invalid tts_batch_size_overrides entry in local_config.json: {_checkpoint!r}={_batch_size!r}")
    TTS_MODELS[_checkpoint] = {**TTS_MODELS[_checkpoint], "batchSize": int(_batch_size)}


def get_tts_model(checkpoint: str) -> dict[str, Any]:
    try:
        return TTS_MODELS[checkpoint]
    except KeyError:
        raise ValueError(f"Unknown TTS model: {checkpoint}") from None


def resolve_num_steps(checkpoint: str, num_steps: int | None) -> int:
    model = get_tts_model(checkpoint)
    steps = model["defaultSteps"] if num_steps is None else int(num_steps)
    if not 1 <= steps <= 100:
        raise ValueError("num_steps must be between 1 and 100")
    return steps


def runtime_configuration_key(payload: dict[str, Any]) -> tuple:
    """Only fields that require unloading the model; sampling settings do not."""
    return (payload["checkpoint"],)


def reference_runtime_fingerprint(
    asset_fingerprint: str, checkpoint: str, codec_precision: str,
    max_ref_seconds: float, ref_normalize_db: float,
) -> str:
    model = get_tts_model(checkpoint)
    runtime_fingerprint_payload = {
        "asset_fingerprint": asset_fingerprint,
        "checkpoint": checkpoint,
        "codec_repo": model["codecRepo"],
        "checkpoint_revision": model["revision"],
        "codec_revision": model["codecRevision"],
        "codec_precision": codec_precision,
        "max_ref_seconds": float(max_ref_seconds),
        "ref_normalize_db": float(ref_normalize_db),
        "ref_ensure_max": True,
        "reference_preprocessing_version": 1,
    }
    return hashlib.sha256(
        json.dumps(
            runtime_fingerprint_payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
