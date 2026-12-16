from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from .project_service import load_book
from .segment_status_service import REGEN_STATUS_CATEGORIES
from .segment_service import (
    get_segments_view,
    select_tts_segments,
)
from .inline_tag_service import read_inline_tags
from .tts_rules_service import apply_prepared_tts_rules, prepare_tts_rule_application, resolve_tts_rules


def select_generation_items(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
    segment_nos: list[int] | None = None,
    segment_uids: dict[int, str] | None = None,
    rules_snapshot: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if segment_nos is not None:
        requested = {int(number) for number in segment_nos}
        selected = [item for item in select_tts_segments(book_id) if int(item["segment_no"]) in requested]
        if len(selected) != len(requested):
            raise UiError(409, "Selected segment numbers are missing. Refresh the generation plan.", "errors.numbers")
        if segment_uids is not None and segment_uids != {int(item["segment_no"]): item["segment_uid"] for item in selected}:
            raise UiError(409, "Selected segment UIDs have changed. Refresh the generation plan.", "errors.uids")
    else:
        selected = select_tts_segments(
            book_id, start_segment_no=start_segment_no, end_segment_no=end_segment_no,
            limit=limit, offset=offset, speakers=speakers, kinds=kinds, only_unprocessed=only_unprocessed,
        )
    if not selected:
        raise UiError(400, "No segments selected for generation", "errors.noSelection")
    global_rules, book_rules = rules_snapshot or resolve_tts_rules(book_id)
    prepared = prepare_tts_rule_application(global_rules, book_rules)
    tags = read_inline_tags(book_id)
    items = [apply_prepared_tts_rules(item, prepared_rules=prepared) for item in selected]
    for item in items:
        annotation = tags.get(item.get("segment_uid"))
        if annotation is not None:
            if annotation["text"] != item["tts_text"]:
                raise HTTPException(409, f"Inline annotation differs from segment {item['segment_uid']} TTS text")
            item["inline_tag"] = annotation
    return items


def plan_generation_selection(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    include_unprocessed: bool = False,
    include_needs_regen: bool = False,
    include_voice_changed: bool = False,
    include_tts_changed: bool = False,
    include_character_changed: bool = False,
    include_generation_settings_changed: bool = False,
    generation_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    load_book(book_id)
    status_items = sorted(
        get_segments_view(book_id, generation_settings=generation_settings),
        key=lambda item: int(item["segment_no"]),
    )
    range_start = range_end = None
    scoped_items = []
    if status_items:
        first = max(1, int(status_items[0]["segment_no"]))
        last = max(first, int(status_items[-1]["segment_no"]))
        start = first if start_segment_no is None else int(start_segment_no)
        end = last if end_segment_no is None else int(end_segment_no)
        range_start = max(1, min(start, end))
        range_end = max(range_start, start, end)
        scoped_items = [item for item in status_items if range_start <= int(item["segment_no"]) <= range_end]

    range_items = [item for item in scoped_items if item.get("generatable")]
    filters = {
        "unprocessed": include_unprocessed,
        "needs_regen": include_needs_regen,
        "voice_changed": include_voice_changed,
        "tts_changed": include_tts_changed,
        "character_changed": include_character_changed,
        "generation_settings_changed": include_generation_settings_changed,
    }
    reasons: dict[str, list[dict[str, Any]]] = {reason: [] for reason in filters}
    for item in range_items:
        if not item.get("generated"):
            reasons["unprocessed"].append(item)
        if item.get("status_category") in REGEN_STATUS_CATEGORIES:
            reasons["needs_regen"].append(item)
        changes = item.get("change_reasons") or {}
        for reason in ("voice_changed", "tts_changed", "character_changed", "generation_settings_changed"):
            if changes.get(reason):
                reasons[reason].append(item)

    if any(filters.values()):
        selected = (item for reason, enabled in filters.items() if enabled for item in reasons[reason])
    else:
        selected = iter(range_items)
    target_by_segment_no = {int(item["segment_no"]): item for item in selected}
    target_items = [target_by_segment_no[segment_no] for segment_no in sorted(target_by_segment_no)]
    target_segment_nos = [int(item["segment_no"]) for item in target_items]
    skip_count = sum(1 for item in target_items if bool(item.get("skip_tts", False)))
    new_count = sum(1 for item in target_items if not bool(item.get("generated", False)))
    regen_count = len(target_items) - new_count
    return {
        "book_id": book_id,
        "start_segment_no": range_start,
        "end_segment_no": range_end,
        "target_segment_nos": target_segment_nos,
        "target_segment_uids": {int(item["segment_no"]): item["segment_uid"] for item in target_items},
        "scoped_count": len(scoped_items),
        "generatable_count": len(range_items),
        "excluded_count": max(0, len(scoped_items) - len(range_items)),
        "reason_counts": {reason: len(items) for reason, items in reasons.items()},
        "new_count": new_count,
        "regen_count": regen_count,
        "skip_count": skip_count,
        "synthesize_count": max(0, len(target_items) - skip_count),
        "target_count": len(target_items),
    }
