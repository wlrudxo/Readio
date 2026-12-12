from __future__ import annotations

import re

from .project_state_service import acquire_project_operation
from .project_service import get_book_paths, load_book
from .segment_repository import require_text_segments
from .project_snapshot_service import require_current_project_snapshot
from .ruby_annotation_service import enrich_document_ruby, project_segment_ruby, RUBY_SCHEMA_VERSION
from .tts_rules_service import (
    apply_prepared_tts_rules, book_rule_candidate, prepare_tts_rule_application, resolve_tts_rules,
    _save_book_tts_rules_unlocked,
)


def get_reading_evidence(book_id: str, segments: list[dict]) -> tuple[dict[int, dict], bool]:
    """Source ruby and actual TTS text for a bounded reading/labeling window; no writes."""
    model = require_current_project_snapshot(book_id)["document_model"]
    if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
        model = enrich_document_ruby(model)
    global_rules, book_rules = resolve_tts_rules(book_id)
    prepared = prepare_tts_rule_application(global_rules, book_rules)
    # Ruby plus global rules only: lets readers tell which changes come from this book's rules/overrides.
    book_neutral = prepare_tts_rule_application(global_rules, {"items": [], "ruby": book_rules["ruby"]})
    evidence = {}
    for item in project_segment_ruby(segments, model):
        result = apply_prepared_tts_rules(item, prepared_rules=prepared)
        fields = {key: item[key] for key in ("ruby_annotations", "ruby_warnings") if item[key]}
        gaiji_text = book_rules["ruby"]["gaiji"]
        if gaps := [(a["text_start"], gaiji_text.get(a["src"])) for a in item["ruby_annotations"] if a["kind"] == "gaiji"]:
            fields["gaiji_gaps"] = gaps
        if result["tts_text"] != item["text"]:
            fields["tts_text"] = result["tts_text"]
            fields["ruby_text"] = apply_prepared_tts_rules(
                {key: value for key, value in item.items() if key != "tts"}, prepared_rules=book_neutral,
            )["tts_text"]
        if result["skip_tts"]:
            fields["skip_tts"] = True
        evidence[int(item["segment_no"])] = fields
    return evidence, bool(prepared["ruby"]["enabled"])


def get_ai_context(book_id: str) -> str:
    load_book(book_id)
    path = get_book_paths(book_id).ai_context_txt
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def save_ai_context(book_id: str, text: str) -> str:
    load_book(book_id)
    path = get_book_paths(book_id).ai_context_txt
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(text), encoding="utf-8")
    return str(text)


def preview_book_literal_rule(book_id: str, pattern: str, replace: str | None, *, regex: bool = False,
                              action: str = "add", limit: int = 8, until: int | None = None) -> dict:
    return preview_book_rule_changes(
        book_id, [(pattern, replace)], regex=regex, action=action, limit=limit, until=until,
    )[0]


def preview_book_rule_changes(
    book_id: str, changes: list[tuple[str, str | None]], *, regex: bool = False, action: str = "add",
    limit: int = 8, until: int | None = None, save: bool = False,
) -> list[dict]:
    """Compare the two complete rule sets; report each edit against the final batch result."""
    with acquire_project_operation(book_id, "tts_rule_preview", blocking=True):
        model = require_current_project_snapshot(book_id)["document_model"]
        if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
            model = enrich_document_ruby(model)
        global_rules, book_rules = resolve_tts_rules(book_id)
        changes = [(pattern.strip(), replace) for pattern, replace in changes]
        candidate, modes = book_rule_candidate(global_rules, book_rules, changes, action=action, regex=regex)
        current = prepare_tts_rule_application(global_rules, book_rules)
        proposed = prepare_tts_rule_application(global_rules, candidate)
        previews = []
        patterns = []
        for (pattern, replace), mode in zip(changes, modes):
            patterns.append(re.compile(pattern if mode == "regex" else re.escape(pattern)))
            previews.append({
                "action": action, "pattern": pattern, "replace": replace, "mode": mode,
                "ruby_enabled": bool(current["ruby"]["enabled"]),
                **({"until": until} if until is not None else {}),
                "ruby_readings_in_book": {}, "segment_count": 0, "changed_count": 0,
                "unchanged_segment_nos": [], "changed_samples": [],
            })
        segments = [item for item in require_text_segments(book_id, include_scene_breaks=False)
                    if until is None or int(item["segment_no"]) <= until]
        for item in project_segment_ruby(segments, model):
            applied = set()
            before = apply_prepared_tts_rules(item, prepared_rules=current, applied_patterns=applied)["tts_text"]
            after = apply_prepared_tts_rules(item, prepared_rules=proposed, applied_patterns=applied)["tts_text"]
            for preview, compiled in zip(previews, patterns):
                spans = [match.span() for match in compiled.finditer(item["text"])]
                affected = preview["pattern"] in applied
                if not spans and not affected:
                    continue
                preview["segment_count"] += 1
                readings = preview["ruby_readings_in_book"]
                for annotation in item["ruby_annotations"]:
                    if annotation["kind"] != "gaiji" and any(
                        a < annotation["text_end"] and b > annotation["text_start"] for a, b in spans
                    ):
                        key = f"{annotation['base']}={annotation['reading_raw']} ({annotation['kind']})"
                        readings[key] = readings.get(key, 0) + 1
                number = int(item["segment_no"])
                if before == after or not affected:
                    preview["unchanged_segment_nos"].append(number)
                else:
                    preview["changed_count"] += 1
                    if len(preview["changed_samples"]) < limit:
                        preview["changed_samples"].append({"segment_no": number, "before": before, "after": after})
        if save:
            _save_book_tts_rules_unlocked(book_id, candidate)
            for preview in previews:
                preview["saved"] = True
        return previews


def list_gaiji_gaps(book_id: str) -> list[dict]:
    """Alt-less gaiji images outside ruby, grouped by EPUB image path, in first-appearance order."""
    model = require_current_project_snapshot(book_id)["document_model"]
    if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
        model = enrich_document_ruby(model)
    gaiji_text = resolve_tts_rules(book_id)[1]["ruby"]["gaiji"]
    groups: dict[str, dict] = {}
    for item in project_segment_ruby(require_text_segments(book_id, include_scene_breaks=False), model):
        for annotation in item["ruby_annotations"]:
            if annotation["kind"] != "gaiji":
                continue
            group = groups.setdefault(annotation["src"], {
                "src": annotation["src"], "text": gaiji_text.get(annotation["src"]), "segment_nos": [],
                "sample": item["text"][max(0, annotation["text_start"] - 15):annotation["text_start"]] + "〓"
                          + item["text"][annotation["text_start"]:annotation["text_start"] + 15]})
            group["segment_nos"].append(int(item["segment_no"]))
    return list(groups.values())
