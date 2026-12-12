from __future__ import annotations

from collections import Counter
from typing import Any

from .project_snapshot_service import require_current_project_snapshot
from .project_state_service import acquire_project_operation
from .project_service import get_book_paths
from .ruby_annotation_service import enrich_document_ruby, project_segment_ruby
from .ruby_settings_service import load_ruby_settings, ruby_settings_path, validate_ruby_settings, with_derived_ruby_settings
from .tts_rules_service import apply_prepared_tts_rules, prepare_tts_rule_application, resolve_tts_rules
from ..utils.files import read_json, write_json


def preview_book_ruby(book_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    # The gaiji map and kana-size corrections are not part of the ruby form; keep the saved ones.
    proposed = with_derived_ruby_settings(book_id, settings)
    snapshot = require_current_project_snapshot(book_id)
    model = enrich_document_ruby(snapshot["document_model"])
    segments = project_segment_ruby(snapshot["segments"], model)
    global_rules, book_rules = resolve_tts_rules(book_id)
    current = prepare_tts_rule_application(global_rules, book_rules)
    after = prepare_tts_rule_application(global_rules, {**book_rules, "ruby": proposed})
    disabled = prepare_tts_rule_application(global_rules, {**book_rules, "ruby": {"enabled": False}})
    enabled = prepare_tts_rule_application(global_rules, {**book_rules, "ruby": {**proposed, "enabled": True}})
    changes, examples, warnings = [], [], []
    chapters: Counter[str] = Counter()
    chapter_titles = {}
    for item in segments:
        if item.get("content_kind") != "text":
            continue
        chapter_titles[str(item.get("chapter_uid"))] = item.get("chapter_title") or "제목 없는 챕터"
        before_item = apply_prepared_tts_rules(item, prepared_rules=current)
        after_item = apply_prepared_tts_rules(item, prepared_rules=after)
        entry = {"segment_no": item["segment_no"], "segment_uid": item["segment_uid"],
                 "chapter_uid": item.get("chapter_uid"), "text": item["text"],
                 "before": before_item["tts_text"], "after": after_item["tts_text"],
                 "ruby_annotations": item["ruby_annotations"]}
        if any(before_item.get(key) != after_item.get(key) for key in ("tts_text", "skip_tts", "pause_ms")):
            changes.append(entry)
            chapters[str(item.get("chapter_uid"))] += 1
        if any(annotation["kind"] != "gaiji" for annotation in item["ruby_annotations"]):
            examples.append({**entry,
                             "without_ruby": apply_prepared_tts_rules(item, prepared_rules=disabled)["tts_text"],
                             "with_ruby": apply_prepared_tts_rules(item, prepared_rules=enabled)["tts_text"]})
        warnings.extend({"segment_no": item["segment_no"], **warning} for warning in item["ruby_warnings"])
    return {"book_id": book_id, "settings": proposed, "current_settings": load_ruby_settings(book_id),
            "changed_count": len(changes), "chapters": dict(chapters), "chapter_titles": chapter_titles, "changes": changes,
            "examples": examples, "warning_count": len(warnings), "warnings": warnings,
            "project_revision": snapshot["status"]["project_revision"]}


def save_book_ruby_settings(book_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    proposed = validate_ruby_settings(settings)
    with acquire_project_operation(book_id, "ruby_settings", blocking=True):
        _write_enriched_model(book_id)
        write_json(ruby_settings_path(book_id), proposed)
    return proposed


def _write_enriched_model(book_id: str) -> None:
    # Only derived annotations change. Canonical text, segment signature,
    # revision and all existing audio/artifact files remain intact.
    model = enrich_document_ruby(require_current_project_snapshot(book_id)["document_model"])
    write_json(get_book_paths(book_id).document_model_json, model)


def refresh_document_ruby(book_id: str) -> None:
    """Recompute the derived ruby and gaiji annotations after an annotation schema change."""
    with acquire_project_operation(book_id, "ruby_settings", blocking=True):
        _write_enriched_model(book_id)


def update_ruby_corrections(book_id: str, rows: list[dict[str, str]], *, remove: bool = False) -> dict[str, Any]:
    """Add or replace (or remove) manual exact-pair ruby corrections, keeping the rest of the settings."""
    with acquire_project_operation(book_id, "ruby_settings", blocking=True):
        settings = validate_ruby_settings(read_json(ruby_settings_path(book_id), default={"enabled": True, "corrections": []}))
        keys = {(row["base"], row["reading_raw"]) for row in rows}
        kept = [row for row in settings["corrections"] if (row["base"], row["reading_raw"]) not in keys]
        settings = validate_ruby_settings({**settings, "corrections": kept if remove else [*kept, *rows]})
        write_json(ruby_settings_path(book_id), settings)
    return settings
