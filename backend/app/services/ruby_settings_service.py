from __future__ import annotations

from typing import Any
from fastapi import HTTPException
from .project_service import get_book_paths
from ..utils.files import read_json, write_json


def ruby_settings_path(book_id: str):
    return get_book_paths(book_id).project_dir / "ruby_tts.json"


def validate_ruby_settings(settings: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(settings, dict) or type(settings.get("enabled")) is not bool or not isinstance(settings.get("corrections", []), list):
        raise HTTPException(400, "Invalid ruby settings")
    corrections, seen = [], set()
    for row in settings.get("corrections", []):
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip() for k in ("base", "reading_raw", "reading")):
            raise HTTPException(400, "Ruby correction requires base, reading_raw and reading")
        key = (row["base"], row["reading_raw"])
        if key in seen:
            raise HTTPException(400, "Duplicate ruby correction")
        seen.add(key)
        corrections.append({k: row[k] for k in ("base", "reading_raw", "reading")})
    return {"enabled": settings["enabled"], "corrections": corrections}


def gaiji_text_path(book_id: str):
    return get_book_paths(book_id).project_dir / "gaiji_text.json"


def load_gaiji_text(book_id: str) -> dict[str, str]:
    """EPUB image path -> the text it stands for; filled by hand or the labeling CLI (`gaiji set`)."""
    items = read_json(gaiji_text_path(book_id), default={"items": {}})["items"]
    if any(not isinstance(key, str) or not isinstance(value, str) or not value for key, value in items.items()):
        raise HTTPException(400, "gaiji_text.json items must map image paths to non-empty text")
    return items


def save_gaiji_text(book_id: str, items: dict[str, str]) -> None:
    write_json(gaiji_text_path(book_id), {"items": dict(sorted(items.items()))})


def kana_size_path(book_id: str):
    return get_book_paths(book_id).project_dir / "ruby_kana_size.json"


def load_kana_size_corrections(book_id: str) -> list[dict[str, str]]:
    """Generated 並字ルビ corrections (`ruby kana-size`); manual corrections take precedence."""
    return read_json(kana_size_path(book_id), default={"items": []})["items"]


def with_derived_ruby_settings(book_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Validated user ruby settings plus the book's generated inputs, as TTS applies them."""
    return {**validate_ruby_settings(settings), "gaiji": load_gaiji_text(book_id),
            "kana_size": load_kana_size_corrections(book_id)}


def load_ruby_settings(book_id: str) -> dict[str, Any]:
    return with_derived_ruby_settings(
        book_id, read_json(ruby_settings_path(book_id), default={"enabled": True, "corrections": []}))
