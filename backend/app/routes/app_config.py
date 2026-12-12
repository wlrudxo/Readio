from typing import Any

from fastapi import APIRouter, HTTPException

from ..config import (
    APP_CONFIG_PATH,
    DATA_DIR,
    GLOBAL_TTS_RULES_PATH,
    LOCAL_CONFIG_PATH,
    PROJECTS_DIR,
    SOURCE_DIR,
    USER_DATA_DIR,
    get_configured_data_dir,
    save_local_data_dir,
)
from ..services.app_config_service import get_app_config, save_app_config

router = APIRouter(prefix="/app-config", tags=["app-config"])


@router.get("")
def get_app_config_route() -> dict[str, Any]:
    return get_app_config()


@router.put("")
def put_app_config_route(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return save_app_config(payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/data-dir")
def get_data_dir_route() -> dict[str, Any]:
    return {
        "data_dir": str(DATA_DIR),
        "configured_data_dir": get_configured_data_dir(),
        "local_config_path": str(LOCAL_CONFIG_PATH),
        "projects_dir": str(PROJECTS_DIR),
        "source_dir": str(SOURCE_DIR),
        "user_data_dir": str(USER_DATA_DIR),
        "app_config_path": str(APP_CONFIG_PATH),
        "tts_global_rules_path": str(GLOBAL_TTS_RULES_PATH),
    }


@router.put("/data-dir")
def put_data_dir_route(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        next_data_dir = save_local_data_dir(str(payload.get("data_dir") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for child in [
        next_data_dir / "projects",
        next_data_dir / "source",
        next_data_dir / "user_data" / "voices" / "assets",
        next_data_dir / "config",
    ]:
        child.mkdir(parents=True, exist_ok=True)
    return {
        "data_dir": str(DATA_DIR),
        "configured_data_dir": str(next_data_dir),
        "local_config_path": str(LOCAL_CONFIG_PATH),
        "restart_required": next_data_dir != DATA_DIR,
    }
