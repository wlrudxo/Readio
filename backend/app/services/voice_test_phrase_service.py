from __future__ import annotations

import hashlib
import re
from typing import Any

from ..config import BACKEND_CONFIG_DIR
from ..utils.files import read_json, write_json


VOICE_TEST_PHRASES_PATH = BACKEND_CONFIG_DIR / "voice_test_phrases.json"
VOICE_TEST_PHRASES_SCHEMA_VERSION = 1


def _phrase_id(value: object, *, text: str, note: str, used_ids: set[str]) -> str:
    candidate = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value or "").strip()).strip("-").lower()
    if not candidate or candidate in used_ids:
        digest = hashlib.sha256(f"{text}\0{note}".encode("utf-8")).hexdigest()[:12]
        candidate = f"phrase-{digest}"
    base = candidate
    suffix = 2
    while candidate in used_ids:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate


def normalize_voice_test_phrases(payload: object) -> dict[str, Any]:
    raw_items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        raise ValueError("Voice test phrase config must contain an items array")

    items: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for index, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise ValueError(f"Voice test phrase item {index + 1} must be an object")
        text = str(raw.get("text") or "").strip()
        if not text:
            raise ValueError(f"Voice test phrase item {index + 1} has no text")
        note = str(raw.get("note") or "").strip()
        items.append(
            {
                "id": _phrase_id(raw.get("id"), text=text, note=note, used_ids=used_ids),
                "text": text,
                "note": note,
                "enabled": raw.get("enabled") is not False,
            }
        )

    return {
        "schema_version": VOICE_TEST_PHRASES_SCHEMA_VERSION,
        "items": items,
    }


def get_voice_test_phrases() -> dict[str, Any]:
    payload = read_json(VOICE_TEST_PHRASES_PATH, default=None)
    if payload is None:
        raise ValueError(f"Voice test phrase config is missing: {VOICE_TEST_PHRASES_PATH}")
    return normalize_voice_test_phrases(payload)


def save_voice_test_phrases(items: list[dict[str, Any]]) -> dict[str, Any]:
    payload = normalize_voice_test_phrases({"items": items})
    write_json(VOICE_TEST_PHRASES_PATH, payload)
    return payload
