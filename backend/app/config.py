import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .utils.files import write_json


ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_CONFIG_DIR = ROOT_DIR / "backend" / "config"
LOCAL_CONFIG_PATH = BACKEND_CONFIG_DIR / "local_config.json"
IRODORI_TTS_DIR_ENV = "AI_AUDIOBOOK_IRODORI_TTS_DIR"


def _read_local_config() -> dict[str, Any]:
    try:
        payload = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read local config: {LOCAL_CONFIG_PATH}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Local config must be an object: {LOCAL_CONFIG_PATH}")
    return payload


def _resolve_data_dir() -> Path:
    raw = get_configured_data_dir()
    return resolve_data_dir_value(raw)


def get_configured_data_dir() -> str:
    value = str(os.environ.get("AI_AUDIOBOOK_DATA_DIR") or _read_local_config().get("data_dir") or "").strip()
    if not value:
        raise RuntimeError(f"Data directory is not configured. Set absolute data_dir in {LOCAL_CONFIG_PATH} or AI_AUDIOBOOK_DATA_DIR.")
    return value


def get_configured_irodori_tts_dir() -> str:
    raw = os.environ.get(IRODORI_TTS_DIR_ENV) or _read_local_config().get("irodori_tts_dir")
    value = str(raw or "").strip()
    if not value:
        raise RuntimeError(
            "Irodori-TTS path is not configured. Set the absolute 'irodori_tts_dir' path in "
            f"{LOCAL_CONFIG_PATH} or set {IRODORI_TTS_DIR_ENV}."
        )
    return value


def resolve_irodori_tts_dir() -> Path:
    configured = get_configured_irodori_tts_dir()
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise RuntimeError(
            f"Configured irodori_tts_dir must be an absolute path: {configured!r} ({LOCAL_CONFIG_PATH})"
        )
    resolved = path.resolve()
    if not resolved.is_dir():
        raise RuntimeError(
            f"Configured Irodori-TTS directory does not exist: {resolved} ({LOCAL_CONFIG_PATH})"
        )
    package_dir = resolved / "irodori_tts"
    if not package_dir.is_dir():
        raise RuntimeError(
            f"Configured Irodori-TTS directory is invalid; missing package directory: {package_dir}"
        )
    return resolved


def resolve_data_dir_value(value: str | Path) -> Path:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("data_dir is required")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("data_dir must be an absolute path")
    return path.resolve()


def save_local_data_dir(value: str | Path) -> Path:
    data_dir = resolve_data_dir_value(value)
    payload = _read_local_config()
    payload["data_dir"] = str(data_dir)
    write_json(LOCAL_CONFIG_PATH, payload)
    return data_dir


DATA_DIR = _resolve_data_dir()
PROJECTS_DIR = DATA_DIR / "projects"
SOURCE_DIR = DATA_DIR / "source"
USER_DATA_DIR = DATA_DIR / "user_data"
SHARED_CONFIG_DIR = DATA_DIR / "config"
GLOBAL_TTS_RULES_PATH = SHARED_CONFIG_DIR / "tts_global_rules.json"
APP_CONFIG_PATH = SHARED_CONFIG_DIR / "app_config.json"


def _resolve_local_runtime_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        return (Path(local_app_data) / "AI_AudioBookMaker").resolve()
    return (Path(tempfile.gettempdir()) / "AI_AudioBookMaker").resolve()


LOCAL_RUNTIME_ROOT = _resolve_local_runtime_root()
LOCAL_PROJECT_WORKSPACE_ROOT = LOCAL_RUNTIME_ROOT / "projects"
LOCAL_REFERENCE_CACHE_DIR = LOCAL_RUNTIME_ROOT / "reference_latents"


def _resolve_local_voice_source_sets_dir() -> Path:
    return (_resolve_local_runtime_root() / "voice_sources").resolve()


LOCAL_VOICE_SOURCE_SETS_DIR = _resolve_local_voice_source_sets_dir()


def _resolve_local_tts_work_dir() -> Path:
    raw = os.environ.get("AI_AUDIOBOOK_TTS_WORK_DIR") or _read_local_config().get("tts_work_dir")
    if raw:
        return Path(str(raw)).expanduser().resolve()
    return (_resolve_local_runtime_root() / "tts_jobs").resolve()


LOCAL_TTS_WORK_DIR = _resolve_local_tts_work_dir()


def _resolve_local_tts_samples_dir() -> Path:
    return (_resolve_local_runtime_root() / "tts_samples").resolve()


LOCAL_TTS_SAMPLES_DIR = _resolve_local_tts_samples_dir()


def _resolve_local_voice_test_runs_dir() -> Path:
    return (_resolve_local_runtime_root() / "voice_tests").resolve()


LOCAL_VOICE_TEST_RUNS_DIR = _resolve_local_voice_test_runs_dir()
