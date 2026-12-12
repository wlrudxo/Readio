"""The segment manifest stamps the inputs segments were built from.

Segments are current exactly when that stamp matches the current inputs:
the segmentation rules in code, the book's segmentation settings, the document
model text, and manual splits.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from .project_service import get_book_paths
from ..utils.files import read_json, write_json


CURRENT_SEGMENTATION_RULESET_VERSION = "segmentation-rules-2026-09-28.1"
SEGMENT_MANIFEST_SCHEMA_VERSION = 1
SEGMENTATION_SETTINGS_FILE = "segmentation_settings.json"
DEFAULT_SEGMENTATION_SETTINGS = {"split_double_quotes": False}


def segmentation_settings_path(book_id: str):
    return get_book_paths(book_id).segments_dir / SEGMENTATION_SETTINGS_FILE


def load_segmentation_settings(book_id: str) -> dict[str, Any]:
    """Book-level splitting options; a missing file means the defaults."""
    stored = read_json(segmentation_settings_path(book_id), default={})
    unknown = set(stored) - set(DEFAULT_SEGMENTATION_SETTINGS)
    if unknown or not all(isinstance(value, bool) for value in stored.values()):
        raise ValueError(f"Invalid segmentation settings for {book_id}: {stored}")
    return {**DEFAULT_SEGMENTATION_SETTINGS, **stored}


def save_segmentation_settings(book_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    write_json(segmentation_settings_path(book_id), settings)
    return load_segmentation_settings(book_id)


def current_segmentation_ruleset(segmentation_settings: dict[str, Any]) -> dict[str, Any]:
    return {"version": CURRENT_SEGMENTATION_RULESET_VERSION, "settings": segmentation_settings}


def _sha1(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(encoded).hexdigest()


def document_model_segment_signature(document_model: dict[str, Any]) -> str:
    return _sha1({
        "schema_version": document_model.get("schema_version"),
        "chapters": document_model.get("reader_chapters"),
        "spine": [
            {
                "path": item.get("path"),
                "role": item.get("role"),
                "include_in_segments": bool(item.get("include_in_segments")),
                "blocks": [
                    {
                        "block_index": block.get("block_index"),
                        "content_kind": block.get("content_kind"),
                        "text_kind": block.get("text_kind"),
                        "text": block.get("text"),
                    }
                    for block in item.get("blocks", [])
                ],
            }
            for item in document_model.get("spine", [])
        ],
    })


def segment_override_signature(segment_overrides: dict[str, Any]) -> str:
    """Hash only override fields that can change generated segment boundaries."""
    splits = [
        {
            "source": {
                key: split.get("source", {}).get(key)
                for key in ("path", "block_index", "text_start", "text_end")
            },
            "parts": split.get("parts"),
        }
        for split in segment_overrides.get("splits", [])
    ]
    splits.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return _sha1({"schema_version": segment_overrides.get("schema_version", 1), "splits": splits})


def read_segment_manifest(book_id: str) -> dict[str, Any] | None:
    return read_json(get_book_paths(book_id).segment_manifest_json, default=None)


def build_segment_manifest(
    *,
    segments: list[dict[str, Any]],
    document_model: dict[str, Any],
    segment_overrides: dict[str, Any],
    segmentation_settings: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": SEGMENT_MANIFEST_SCHEMA_VERSION,
        "segmentation_ruleset": current_segmentation_ruleset(segmentation_settings),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "document_model_segment_signature": document_model_segment_signature(document_model),
        "segment_override_signature": segment_override_signature(segment_overrides),
        "segment_count": len(segments),
    }


def write_segment_manifest(
    book_id: str,
    *,
    segments: list[dict[str, Any]],
    document_model: dict[str, Any],
    segment_overrides: dict[str, Any],
    segmentation_settings: dict[str, Any],
) -> dict[str, Any]:
    manifest = build_segment_manifest(
        segments=segments, document_model=document_model, segment_overrides=segment_overrides,
        segmentation_settings=segmentation_settings,
    )
    write_json(get_book_paths(book_id).segment_manifest_json, manifest)
    return manifest


def describe_segment_manifest_status(
    manifest: dict[str, Any] | None,
    *,
    document_model: dict[str, Any],
    segment_overrides: dict[str, Any],
    segmentation_settings: dict[str, Any],
    segment_count: int | None = None,
) -> dict[str, Any]:
    """Compare the manifest stamp with current inputs; the remaining fields are for display."""
    current = current_segmentation_ruleset(segmentation_settings)
    if manifest is None:
        return {"status": "unknown", "current": current, "stored": None, "mismatches": ["segment_manifest_missing"]}
    mismatches = [
        name
        for name, stored, now in (
            ("version", manifest["segmentation_ruleset"]["version"], current["version"]),
            ("segmentation_settings", manifest["segmentation_ruleset"].get("settings"), current["settings"]),
            ("document_model", manifest["document_model_segment_signature"],
             document_model_segment_signature(document_model)),
            ("segment_overrides", manifest["segment_override_signature"],
             segment_override_signature(segment_overrides)),
        )
        if stored != now
    ]
    if segment_count is not None and manifest["segment_count"] != segment_count:
        mismatches.append("segment_count")
    return {
        "status": "stale" if mismatches else "current",
        "current": current,
        "stored": manifest["segmentation_ruleset"],
        "generated_at": manifest.get("generated_at"),
        "segment_count": manifest.get("segment_count"),
        "mismatches": mismatches,
    }
