from __future__ import annotations

import math
import json
from pathlib import Path
from typing import Any

from .tts_model_service import TTS_MODELS


_DEFAULTS_PATH = Path(__file__).resolve().parents[3] / "shared" / "tts_defaults.json"
_DEFAULTS = json.loads(_DEFAULTS_PATH.read_text(encoding="utf-8"))


def default_app_tts_settings() -> dict[str, Any]:
    return {**_DEFAULTS, "modelSteps": {}}


DEFAULT_NUM_STEPS = _DEFAULTS["numSteps"]
DEFAULT_CHECKPOINT = _DEFAULTS["checkpoint"]
DEFAULT_PRECISION_MODE = _DEFAULTS["precisionMode"]
DEFAULT_SEED_BASE = _DEFAULTS["seedBase"]
DEFAULT_MAX_REF_SECONDS = _DEFAULTS["maxRefSeconds"]
MIN_MAX_REF_SECONDS = 1.0
MAX_MAX_REF_SECONDS = 120.0
DEFAULT_REF_NORMALIZE_DB = _DEFAULTS["refNormalizeDb"]
DEFAULT_CFG_GUIDANCE_MODE = _DEFAULTS["cfgGuidanceMode"]
DEFAULT_CFG_SCALE_SPEAKER = _DEFAULTS["cfgScaleSpeaker"]
DEFAULT_TRUNCATION_FACTOR = _DEFAULTS["truncationFactor"]
DEFAULT_RESCALE_K = _DEFAULTS["rescaleK"]
DEFAULT_RESCALE_SIGMA = _DEFAULTS["rescaleSigma"]
DEFAULT_IRODORI_WORKER_COUNT = _DEFAULTS["irodoriWorkerCount"]
DEFAULT_SAME_SPEAKER_PAUSE_MS = _DEFAULTS["sameSpeakerPauseMs"]
DEFAULT_PARAGRAPH_BREAK_PAUSE_MS = _DEFAULTS["paragraphBreakPauseMs"]
DEFAULT_SPEAKER_CHANGE_PAUSE_MS = _DEFAULTS["speakerChangePauseMs"]

COMPARABLE_GENERATION_SETTING_FIELDS = (
    "checkpoint",
    "num_steps",
    "precision_mode",
    "max_ref_seconds",
    "ref_normalize_db",
    "cfg_guidance_mode",
    "cfg_scale_speaker",
    "truncation_factor",
    "rescale_k",
    "rescale_sigma",
)


def optional_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return float(value)


def _value_or_default(payload: dict[str, Any], key: str, default: Any) -> Any:
    value = payload.get(key)
    return default if value is None else value


def normalize_max_ref_seconds(value: Any) -> float:
    normalized = float(value)
    if (
        not math.isfinite(normalized)
        or normalized < MIN_MAX_REF_SECONDS
        or normalized > MAX_MAX_REF_SECONDS
    ):
        raise ValueError(
            f"max_ref_seconds must be between {MIN_MAX_REF_SECONDS:g} "
            f"and {MAX_MAX_REF_SECONDS:g}"
        )
    return normalized


def normalize_generation_settings_snapshot(raw: dict[str, Any] | None) -> dict[str, int | float | str | None]:
    payload = raw if isinstance(raw, dict) else {}
    checkpoint = str(_value_or_default(payload, "checkpoint", DEFAULT_CHECKPOINT)).strip()
    # Historical snapshots may refer to models no longer in the selectable catalog.
    model = TTS_MODELS.get(checkpoint)
    snapshot = {
        "checkpoint": checkpoint,
        "num_steps": max(1, int(_value_or_default(payload, "num_steps", model["defaultSteps"] if model else DEFAULT_NUM_STEPS))),
        "precision_mode": str(
            _value_or_default(payload, "precision_mode", DEFAULT_PRECISION_MODE)
            or DEFAULT_PRECISION_MODE
        ).strip().lower(),
        "seed_base": int(_value_or_default(payload, "seed_base", DEFAULT_SEED_BASE)),
        "max_ref_seconds": normalize_max_ref_seconds(
            _value_or_default(payload, "max_ref_seconds", DEFAULT_MAX_REF_SECONDS)
        ),
        "ref_normalize_db": float(
            _value_or_default(payload, "ref_normalize_db", DEFAULT_REF_NORMALIZE_DB)
        ),
        "cfg_guidance_mode": str(
            _value_or_default(payload, "cfg_guidance_mode", DEFAULT_CFG_GUIDANCE_MODE)
            or DEFAULT_CFG_GUIDANCE_MODE
        ).strip().lower(),
        "cfg_scale_speaker": float(
            _value_or_default(payload, "cfg_scale_speaker", DEFAULT_CFG_SCALE_SPEAKER)
        ),
        "truncation_factor": optional_float(
            _value_or_default(payload, "truncation_factor", DEFAULT_TRUNCATION_FACTOR)
        ),
        "rescale_k": optional_float(_value_or_default(payload, "rescale_k", DEFAULT_RESCALE_K)),
        "rescale_sigma": optional_float(
            _value_or_default(payload, "rescale_sigma", DEFAULT_RESCALE_SIGMA)
        ),
    }
    if model and model["flowParameterization"] == "meanflow":
        # RF-only controls have no effect on MF audio or regeneration decisions.
        for field in ("cfg_guidance_mode", "cfg_scale_speaker", "truncation_factor", "rescale_k", "rescale_sigma"):
            snapshot[field] = None
    return snapshot


def normalize_comparable_generation_settings(raw: dict[str, Any] | None) -> dict[str, int | float | str | None]:
    snapshot = normalize_generation_settings_snapshot(raw)
    return {field: snapshot[field] for field in COMPARABLE_GENERATION_SETTING_FIELDS}


def is_generation_settings_changed(
    *,
    timeline_item: dict[str, Any],
    generation_settings: dict[str, Any] | None,
    inline_tag: dict | None = None,
) -> bool:
    if timeline_item.get("inline_tag_snapshot") != inline_tag:
        return True
    if generation_settings is None:
        return False
    expected = normalize_comparable_generation_settings(generation_settings)
    snapshot = timeline_item.get("generation_settings_snapshot")
    if not isinstance(snapshot, dict):
        return True
    if not snapshot.get("checkpoint"):
        return True
    # Archived audio keeps its original settings after its model leaves the catalog.
    if snapshot["checkpoint"] not in TTS_MODELS:
        return False
    return normalize_comparable_generation_settings(snapshot) != expected
