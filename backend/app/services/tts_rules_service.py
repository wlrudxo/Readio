from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import GLOBAL_TTS_RULES_PATH
from ..services.project_service import get_book_paths, load_book
from ..services.project_state_service import acquire_project_operation
from ..services.text_segmentation_service import is_scene_break_text
from ..utils.files import read_json, write_json
from .ruby_annotation_service import ruby_tts_input, replace_unprotected
from .ruby_settings_service import load_ruby_settings

RULE_MODE_LITERAL = "literal"
RULE_MODE_REGEX = "regex"
RULE_MODE_SKIP = "skip"
RULE_SCOPE_GLOBAL = "global"
RULE_SCOPE_PROJECT = "project"
DEFAULT_SKIP_PAUSE_MS = 1200
VALID_RULE_MODES = {RULE_MODE_LITERAL, RULE_MODE_REGEX, RULE_MODE_SKIP}
VALID_RULE_SCOPES = {RULE_SCOPE_GLOBAL, RULE_SCOPE_PROJECT}
DEFAULT_SCENE_BREAK_SKIP_RULE_ID = "default-scene-break-skip"


def _default_scene_break_skip_rule(pause_ms: int = DEFAULT_SKIP_PAUSE_MS) -> dict[str, Any]:
    return {
        "id": DEFAULT_SCENE_BREAK_SKIP_RULE_ID,
        "scope": RULE_SCOPE_GLOBAL,
        "mode": RULE_MODE_SKIP,
        "pattern": r"^(?=.*[＊*◇◆□■○●△▲▽▼…・ー－—─])[\s　＊*◇◆□■○●△▲▽▼…・ー－—─]+$",
        "replace": "",
        "pause_ms": pause_ms,
        "enabled": True,
    }


def _is_default_scene_break_skip_rule(item: dict[str, Any]) -> bool:
    return str(item.get("id") or "") == DEFAULT_SCENE_BREAK_SKIP_RULE_ID


def _ensure_global_default_rule(items: list[dict[str, Any]], pause_ms: int) -> list[dict[str, Any]]:
    filtered = [item for item in items if not _is_default_scene_break_skip_rule(item)]
    return [_default_scene_break_skip_rule(pause_ms), *filtered]


def _normalize_rule_mode(value: Any) -> str:
    raw = str(value or RULE_MODE_LITERAL).strip().lower()
    if raw in VALID_RULE_MODES:
        return raw
    if raw in {"string", "text", "replacement"}:
        return RULE_MODE_LITERAL
    return RULE_MODE_REGEX if raw == "regexp" else RULE_MODE_LITERAL


def _normalize_rule_item(item: dict[str, Any], *, fallback_scope: str | None = None) -> dict[str, Any] | None:
    pattern = str(item.get("pattern") or item.get("from") or "").strip()
    if not pattern:
        return None

    mode = _normalize_rule_mode(item.get("mode") or item.get("kind") or item.get("type"))
    scope = str(item.get("scope") or fallback_scope or RULE_SCOPE_PROJECT).strip().lower()
    if scope not in VALID_RULE_SCOPES:
        scope = RULE_SCOPE_PROJECT

    if mode == RULE_MODE_SKIP:
        replace = ""
        pause = item.get("pause_ms")
        if pause in (None, ""):
            pause = item.get("replace") or DEFAULT_SKIP_PAUSE_MS
        pause_ms = int(pause)
    else:
        replace = str(item.get("replace") if item.get("replace") is not None else item.get("to") or "")
        pause_ms = None

    return {
        "id": str(item.get("id") or uuid.uuid4().hex),
        "scope": scope,
        "mode": mode,
        "pattern": pattern,
        "replace": replace,
        "pause_ms": pause_ms,
        "enabled": bool(item.get("enabled", True)),
    }


def _normalize_rules_payload(
    data: dict[str, Any] | None,
    *,
    fallback_scope: str | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    payload = data if isinstance(data, dict) else {}
    normalized_items: list[dict[str, Any]] = []

    if isinstance(payload.get("items"), list):
        for item in payload["items"]:
            if not isinstance(item, dict):
                continue
            normalized = _normalize_rule_item(item, fallback_scope=fallback_scope)
            if normalized:
                normalized_items.append(normalized)
    else:
        for item in payload.get("replacements", []):
            if not isinstance(item, dict):
                continue
            normalized = _normalize_rule_item(
                {
                    "mode": RULE_MODE_LITERAL,
                    "pattern": item.get("from"),
                    "replace": item.get("to"),
                },
                fallback_scope=fallback_scope,
            )
            if normalized:
                normalized_items.append(normalized)
        for item in payload.get("regex_rules", []):
            if not isinstance(item, dict):
                continue
            normalized = _normalize_rule_item(
                {
                    "mode": RULE_MODE_REGEX,
                    "pattern": item.get("pattern"),
                    "replace": item.get("replace"),
                },
                fallback_scope=fallback_scope,
            )
            if normalized:
                normalized_items.append(normalized)
        for pattern in payload.get("skip_patterns", []):
            normalized = _normalize_rule_item(
                {
                    "mode": RULE_MODE_SKIP,
                    "pattern": pattern,
                    "pause_ms": payload.get("scene_break_pause_ms", DEFAULT_SKIP_PAUSE_MS),
                },
                fallback_scope=fallback_scope,
            )
            if normalized:
                normalized_items.append(normalized)

    normalized: dict[str, Any] = {"items": normalized_items if (normalized_items or allow_empty) else []}
    scene_pause = payload.get("scene_break_pause_ms")
    if scene_pause not in (None, ""):
        normalized["scene_break_pause_ms"] = int(scene_pause)
    return normalized


def _serialize_rules_payload(payload: dict[str, Any]) -> dict[str, Any]:
    items = []
    for item in payload.get("items", []):
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "id": str(item.get("id") or uuid.uuid4().hex),
                "mode": _normalize_rule_mode(item.get("mode")),
                "pattern": str(item.get("pattern") or ""),
                "replace": str(item.get("replace") or ""),
                "pause_ms": int(item.get("pause_ms") or 0) if item.get("pause_ms") is not None else None,
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return {**payload, "items": items}


def load_global_tts_rules() -> dict[str, Any]:
    payload = _normalize_rules_payload(
        read_json(GLOBAL_TTS_RULES_PATH, default={}) or {},
        fallback_scope=RULE_SCOPE_GLOBAL,
        allow_empty=True,
    )
    pause_ms = payload.setdefault("scene_break_pause_ms", DEFAULT_SKIP_PAUSE_MS)
    payload["items"] = _ensure_global_default_rule(payload["items"], pause_ms)
    return payload


def load_book_tts_rules(book_id: str) -> dict[str, Any]:
    load_book(book_id)
    payload = _normalize_rules_payload(
        read_json(get_book_paths(book_id).tts_rules_json, default={}) or {},
        fallback_scope=RULE_SCOPE_PROJECT,
        allow_empty=True,
    )
    payload["items"] = [item for item in payload["items"] if not _is_default_scene_break_skip_rule(item)]
    return payload


def _validate_rule_patterns(items: list[dict[str, Any]]) -> None:
    for row, rule in enumerate(items, start=1):
        if rule["mode"] == RULE_MODE_LITERAL:
            continue
        try:
            compiled = re.compile(rule["pattern"])
            if rule["mode"] == RULE_MODE_REGEX:
                # Python parses group references in the replacement even without a match.
                compiled.sub(rule["replace"], "")
        except (re.error, IndexError, OverflowError) as exc:
            scope = "전역" if rule["scope"] == RULE_SCOPE_GLOBAL else "책"
            raise HTTPException(status_code=400, detail={
                "message": f"{scope} 읽기 규칙 {row}행 ({rule['pattern']}) 오류 · {exc}",
                "ui": {"code": "rules.global" if rule["scope"] == RULE_SCOPE_GLOBAL else "rules.book",
                       "params": [row, rule["pattern"], str(exc)]},
                "scope": rule["scope"], "row": row, "id": rule.get("id"),
            }) from exc


def save_global_tts_rules(data: dict[str, Any]) -> dict[str, Any]:
    payload = _normalize_rules_payload(data, fallback_scope=RULE_SCOPE_GLOBAL, allow_empty=True)
    pause_ms = payload.setdefault("scene_break_pause_ms", DEFAULT_SKIP_PAUSE_MS)
    payload["items"] = _ensure_global_default_rule(payload["items"], pause_ms)
    _validate_rule_patterns(payload["items"])
    serialized = _serialize_rules_payload(payload)
    write_json(GLOBAL_TTS_RULES_PATH, serialized)
    return load_global_tts_rules()


def _save_book_tts_rules_unlocked(book_id: str, data: dict[str, Any]) -> dict[str, Any]:
    load_book(book_id)
    payload = _normalize_rules_payload(data, fallback_scope=RULE_SCOPE_PROJECT, allow_empty=True)
    payload["items"] = [item for item in payload["items"] if not _is_default_scene_break_skip_rule(item)]
    serialized = _serialize_rules_payload(payload)
    write_json(get_book_paths(book_id).tts_rules_json, serialized)
    return load_book_tts_rules(book_id)


def get_combined_tts_rules(book_id: str) -> dict[str, Any]:
    global_rules = load_global_tts_rules()
    book_rules = load_book_tts_rules(book_id)
    return {
        "mode": "combined_scoped",
        "scopes": {
            "global_path": str(GLOBAL_TTS_RULES_PATH),
            "project_path": str(get_book_paths(book_id).tts_rules_json),
        },
        "items": [
            *[{**item, "scope": RULE_SCOPE_GLOBAL} for item in global_rules.get("items", [])],
            *[{**item, "scope": RULE_SCOPE_PROJECT} for item in book_rules.get("items", [])],
        ],
    }


def save_combined_tts_rules(book_id: str, data: dict[str, Any]) -> dict[str, Any]:
    payload = _normalize_rules_payload(data, allow_empty=True)
    global_items = [{**item, "scope": RULE_SCOPE_GLOBAL} for item in payload["items"] if item.get("scope") == RULE_SCOPE_GLOBAL]
    project_items = [{**item, "scope": RULE_SCOPE_PROJECT} for item in payload["items"] if item.get("scope") != RULE_SCOPE_GLOBAL]
    _validate_rule_patterns(project_items)
    with acquire_project_operation(book_id, "tts_rules_replace", blocking=True):
        book_rules = load_book_tts_rules(book_id)
        scene_rule = next((item for item in global_items if _is_default_scene_break_skip_rule(item)), None)
        global_pause = scene_rule["pause_ms"] if scene_rule else load_global_tts_rules()["scene_break_pause_ms"]
        save_global_tts_rules({"items": global_items, "scene_break_pause_ms": global_pause})
        _save_book_tts_rules_unlocked(book_id, {**book_rules, "items": project_items})
        return get_combined_tts_rules(book_id)


def book_rule_candidate(
    global_rules: dict, book_rules: dict, changes: list[tuple[str, str | None]], *, action: str, regex: bool,
) -> tuple[dict, list[str]]:
    """Build the exact ordered book file for the whole edit without mutating the current rules."""
    items = [dict(rule) for rule in book_rules["items"]]
    modes = []
    for pattern, replace in changes:
        if not pattern:
            raise UiError(400, "A TTS rule pattern cannot be empty", "errors.emptyPattern")
        if action == "add":
            if any(rule["pattern"] == pattern for rule in [*global_rules["items"], *items]):
                raise HTTPException(status_code=409, detail=f"a TTS rule for {pattern!r} already exists")
            mode = RULE_MODE_REGEX if regex else RULE_MODE_LITERAL
            items.append({"scope": RULE_SCOPE_PROJECT, "mode": mode, "pattern": pattern,
                          "replace": replace, "enabled": True})
        else:
            matches = [rule for rule in items if rule["pattern"] == pattern and rule["mode"] != RULE_MODE_SKIP]
            if not matches:
                raise HTTPException(status_code=404, detail=f"no book TTS rule for {pattern!r}; see `tts-rules list`")
            mode = matches[0]["mode"]
            if action == "update":
                for rule in matches:
                    rule["replace"] = replace
            else:
                items = [rule for rule in items if rule not in matches]
        modes.append(mode)
    _validate_rule_patterns(items)
    return {**book_rules, "items": items}, modes


def _edit_book_rule(book_id: str, action: str, pattern: str, replace: str | None, regex: bool = False) -> dict:
    with acquire_project_operation(book_id, "tts_rules_replace", blocking=True):
        candidate, _ = book_rule_candidate(
            load_global_tts_rules(), load_book_tts_rules(book_id), [(pattern.strip(), replace)],
            action=action, regex=regex,
        )
        return _save_book_tts_rules_unlocked(book_id, candidate)


def add_book_literal_rule(book_id: str, pattern: str, replace: str, *, regex: bool = False) -> dict[str, Any]:
    return _edit_book_rule(book_id, "add", pattern, replace, regex)


def update_book_rule(book_id: str, pattern: str, replace: str) -> dict[str, Any]:
    return _edit_book_rule(book_id, "update", pattern, replace)


def remove_book_rule(book_id: str, pattern: str) -> dict[str, Any]:
    return _edit_book_rule(book_id, "remove", pattern, None)


def _enabled_rule_items(items: list[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    return [
        item
        for item in items
        if bool(item.get("enabled", True))
        and _normalize_rule_mode(item.get("mode")) == mode
        and str(item.get("pattern") or "")
    ]


def _combined_literal_rule_items(
    global_items: list[dict[str, Any]],
    book_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    scoped_items = [
        (item, 1)
        for item in global_items
        if bool(item.get("enabled", True))
        and _normalize_rule_mode(item.get("mode")) == RULE_MODE_LITERAL
        and str(item.get("pattern") or "")
    ] + [
        (item, 0)
        for item in book_items
        if bool(item.get("enabled", True))
        and _normalize_rule_mode(item.get("mode")) == RULE_MODE_LITERAL
        and str(item.get("pattern") or "")
    ]
    return [
        item
        for item, _scope_rank in sorted(
            scoped_items,
            key=lambda scoped: (
                -len(str(scoped[0].get("pattern") or "")),
                scoped[1],
            ),
        )
    ]


def prepare_tts_rule_application(
    global_rules: dict[str, Any],
    book_rules: dict[str, Any],
) -> dict[str, Any]:
    return {
        # Required: a missing ruby setting would silently read ruby bases as plain text.
        "ruby": book_rules["ruby"],
        "global": {
            "skip": [r for r in _enabled_rule_items(global_rules.get("items", []), RULE_MODE_SKIP)
                     if not _is_default_scene_break_skip_rule(r)],
            "regex": _enabled_rule_items(global_rules.get("items", []), RULE_MODE_REGEX),
        },
        "book": {
            "skip": _enabled_rule_items(book_rules.get("items", []), RULE_MODE_SKIP),
            "regex": _enabled_rule_items(book_rules.get("items", []), RULE_MODE_REGEX),
        },
        "combined": {
            "literal": _combined_literal_rule_items(
                global_rules.get("items", []),
                book_rules.get("items", []),
            ),
        },
        "scene_break_pause_ms": book_rules.get(
            "scene_break_pause_ms", global_rules.get("scene_break_pause_ms", DEFAULT_SKIP_PAUSE_MS),
        ),
    }


def apply_prepared_tts_rules(
    item: dict[str, Any],
    *,
    prepared_rules: dict[str, Any],
    applied_patterns: set[str] | None = None,
) -> dict[str, Any]:
    text, protected = ruby_tts_input(item, prepared_rules.get("ruby", {}))
    text_kind = str(item.get("text_kind") or "")

    if text_kind == "scene_break" or is_scene_break_text(text):
        return {
            **item,
            "tts_text": "",
            "skip_tts": True,
            "pause_ms": prepared_rules["scene_break_pause_ms"],
        }

    for scope in ("global", "book"):
        for rule in prepared_rules[scope]["skip"]:
            if re.fullmatch(rule["pattern"], text):
                return {
                    **item,
                    "tts_text": "",
                    "skip_tts": True,
                    "pause_ms": int(rule.get("pause_ms", DEFAULT_SKIP_PAUSE_MS)),
                }

    regex_text = text
    for rules, regex in ((prepared_rules["combined"]["literal"], False),
                         (prepared_rules["global"]["regex"], True),
                         (prepared_rules["book"]["regex"], True)):
        for rule in rules:
            before = regex_text
            regex_text, protected = replace_unprotected(
                regex_text, protected, str(rule["pattern"]), str(rule.get("replace") or ""), regex=regex,
            )
            if applied_patterns is not None and before != regex_text and rule.get("scope") != RULE_SCOPE_GLOBAL:
                applied_patterns.add(rule["pattern"])
    if not regex_text.strip():
        raise ValueError(f"TTS rules produced empty text; use a skip rule: segment={item.get('segment_no')}")

    return {
        **item,
        "tts_text": regex_text,
        "skip_tts": False,
        "pause_ms": None,
    }


def apply_tts_rules_with_rules(
    item: dict[str, Any],
    *,
    global_rules: dict[str, Any],
    book_rules: dict[str, Any],
) -> dict[str, Any]:
    return apply_prepared_tts_rules(
        item, prepared_rules=prepare_tts_rule_application(global_rules, book_rules),
    )


def resolve_tts_rules(book_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    return load_global_tts_rules(), {**load_book_tts_rules(book_id), "ruby": load_ruby_settings(book_id)}


def apply_tts_rules(book_id: str, item: dict[str, Any]) -> dict[str, Any]:
    global_rules, book_rules = resolve_tts_rules(book_id)
    return apply_tts_rules_with_rules(
        item,
        global_rules=global_rules,
        book_rules=book_rules,
    )


def preview_tts_rules(book_id: str, text: str) -> dict[str, Any]:
    sample = apply_tts_rules(book_id, {"text": text, "text_kind": "body"})
    return {
        "text": text,
        "tts_text": sample.get("tts_text"),
        "skip_tts": bool(sample.get("skip_tts", False)),
        "pause_ms": sample.get("pause_ms"),
    }
