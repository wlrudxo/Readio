from __future__ import annotations

from typing import Any

from ..ui_error import UiError
from ..services.project_service import get_book_paths, load_book
from ..services.project_state_service import acquire_project_operation
from ..utils.files import read_json, write_json


def _normalize_cast_item(item: dict[str, Any]) -> dict[str, Any] | None:
    speaker_key = str(item.get("speaker_key") or item.get("id") or "").strip()
    if not speaker_key:
        return None
    name = str(item.get("name") or "").strip() or speaker_key
    ref_audio = item.get("ref_audio")
    return {
        "speaker_key": speaker_key,
        "name": name,
        "ref_audio": str(ref_audio).strip() if ref_audio else None,
    }


def _default_items() -> list[dict[str, Any]]:
    return [
        {
            "speaker_key": "narrator",
            "name": "나레이터",
            "ref_audio": None,
        }
    ]


def _normalize_payload(data: dict[str, Any] | None) -> dict[str, Any]:
    payload = data if isinstance(data, dict) else {}
    items = [
        normalized
        for item in payload.get("items", [])
        if isinstance(item, dict)
        for normalized in [_normalize_cast_item(item)]
        if normalized
    ]
    if not items:
        items = _default_items()
    return {
        "book_title": payload.get("book_title"),
        "items": items,
    }


def get_character_cast(book_id: str) -> dict[str, Any]:
    load_book(book_id)
    paths = get_book_paths(book_id)
    return _normalize_payload(read_json(paths.character_cast_json, default=None))


def save_character_cast(book_id: str, data: dict[str, Any]) -> dict[str, Any]:
    with acquire_project_operation(book_id, "character_cast_replace", blocking=True):
        load_book(book_id)
        paths = get_book_paths(book_id)
        payload = _normalize_payload(data)
        keys = [item["speaker_key"] for item in payload["items"]]
        if len(keys) != len(set(keys)):
            raise UiError(400, "Duplicate character speaker key", "errors.duplicateKey")
        write_json(paths.character_cast_json, payload)
        return payload


def get_character_cast_index(book_id: str) -> dict[str, dict[str, Any]]:
    return {
        item["speaker_key"]: item
        for item in get_character_cast(book_id).get("items", [])
        if item.get("speaker_key")
    }
