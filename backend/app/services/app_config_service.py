from __future__ import annotations

from typing import Any
from fastapi import HTTPException

from ..config import APP_CONFIG_PATH
from ..utils.files import read_json, write_json
from .tts_generation_settings_service import DEFAULT_CHECKPOINT, normalize_max_ref_seconds, default_app_tts_settings
from .tts_model_service import TTS_MODELS, resolve_num_steps

SCHEMA_VERSION = 3


def _default_config() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "app_settings": {
            "hideVisualAssets": False,
            "libraryProgressAlwaysVisible": True,
            "completionSoundEnabled": False,
            "completionSoundId": "windows-notify-system-generic",
            "ttsSampleVoice": "",
            "tts": default_app_tts_settings(),
        },
        "viewer_settings": {
            "theme": "paper",
            "fontFamily": "default",
            "ttsSegmentsEnabled": False,
            "segmentStatusEnabled": False,
            "followPlaybackSegment": False,
            "fontScale": 100,
            "lineHeight": 1.75,
            "contentMaxWidth": 920,
            "paragraphSpacing": 12,
            "ignoreBookStyles": False,
            "justifyText": False,
            "showTocChapterTitles": True,
        },
        "production_defaults": {
            "includeUnprocessed": True,
            "includeNeedsRegen": True,
            "includeVoiceChanged": False,
            "includeTtsChanged": False,
            "includeCharacterChanged": False,
            "includeGenerationSettingsChanged": False,
            "forceFullRange": False,
        },
        "player": {
            "mode": "segment",
            "playbackRate": 1,
            "volume": 1,
            "playbackMode": "continue",
            "timeDisplayMode": "elapsed",
        },
    }


def _merge_dict(base: dict[str, Any], raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return base
    merged = dict(base)
    for key, value in raw.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dict(merged[key], value)
        else:
            merged[key] = value
    return merged


def normalize_app_config(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    config = _merge_dict(_default_config(), raw)
    app_settings = config.get("app_settings")
    if isinstance(app_settings, dict) and isinstance(app_settings.get("tts"), dict):
        tts_settings = app_settings["tts"]
        raw_tts = raw.get("app_settings", {}).get("tts", {})
        steps = raw_tts.get("numSteps")
        if raw.get("schema_version") == 2:
            if tts_settings["cfgGuidanceMode"] == "joint":
                tts_settings["cfgGuidanceMode"] = "independent"
            if tts_settings["checkpoint"] not in TTS_MODELS:
                tts_settings["checkpoint"] = DEFAULT_CHECKPOINT
                steps = None
            tts_settings["modelSteps"] = {key: value for key, value in tts_settings["modelSteps"].items() if key in TTS_MODELS}
        tts_settings["precisionMode"] = "bf16"
        tts_settings["numSteps"] = resolve_num_steps(tts_settings["checkpoint"], steps)
        tts_settings["maxRefSeconds"] = normalize_max_ref_seconds(
            tts_settings.get("maxRefSeconds")
        )
    config["schema_version"] = SCHEMA_VERSION
    config.pop("configured", None)
    viewer_settings = config.get("viewer_settings")
    if isinstance(viewer_settings, dict):
        default_viewer_settings = _default_config()["viewer_settings"]
        config["viewer_settings"] = {
            key: viewer_settings.get(key, default_value)
            for key, default_value in default_viewer_settings.items()
        }
    return config


def get_app_config() -> dict[str, Any]:
    raw = read_json(APP_CONFIG_PATH, default={})
    if raw and raw.get("schema_version") not in (2, SCHEMA_VERSION):
        raise HTTPException(status_code=409, detail=f"Unsupported app config schema: {raw.get('schema_version')!r}")
    normalized = normalize_app_config(raw)
    return {
        **normalized,
        "configured": APP_CONFIG_PATH.exists(),
    }


def save_app_config(payload: dict[str, Any]) -> dict[str, Any]:
    config = normalize_app_config(payload)
    write_json(APP_CONFIG_PATH, config)
    return {
        **config,
        "configured": True,
    }
