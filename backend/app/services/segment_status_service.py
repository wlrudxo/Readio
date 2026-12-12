"""Per-segment production status: label join, generated-audio lookup, change/regeneration decisions, and the compact status view."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .character_cast_service import get_character_cast_index
from .label_service import read_speaker_labels
from .inline_tag_service import read_inline_tags
from .project_service import get_book_paths
from .reference_voice_service import resolve_reference_voice_asset
from .segment_identity_service import segment_number, build_segment_audio_filename, build_segment_uid
from .timeline_service import get_timeline_uid_index
from .tts_generation_settings_service import is_generation_settings_changed
from .tts_rules_service import apply_prepared_tts_rules, prepare_tts_rule_application, resolve_tts_rules


def _snapshot_voice_asset_fingerprint(timeline_item: dict[str, Any]) -> str | None:
    voice_snapshot = timeline_item.get("voice_snapshot")
    if not isinstance(voice_snapshot, dict):
        return None
    value = voice_snapshot.get("asset_fingerprint")
    return str(value) if value else None


def compute_regen_state(
    *,
    timeline_item: dict[str, Any],
    speaker_key: str | None,
    ref_audio: str | None,
    voice_asset_fingerprint: str | None,
    tts_text: str | None,
    skip_tts: bool,
    generation_settings: dict[str, Any] | None,
    has_segment_audio: bool,
    inline_tag: dict | None = None,
) -> tuple[bool, bool]:
    if skip_tts:
        return False, False
    has_timeline = bool(timeline_item)
    if not has_timeline:
        return False, True

    stale = any(
        [
            timeline_item.get("speaker_key_snapshot") != speaker_key,
            timeline_item.get("ref_audio_snapshot") != ref_audio,
            _snapshot_voice_asset_fingerprint(timeline_item) != voice_asset_fingerprint,
            timeline_item.get("tts_text_snapshot") != tts_text,
            bool(timeline_item.get("skip_tts_snapshot", False)) != bool(skip_tts),
        ]
    )

    needs_regen = stale or not has_segment_audio or is_generation_settings_changed(
        timeline_item=timeline_item, generation_settings=generation_settings, inline_tag=inline_tag,
    )
    return stale, needs_regen


def compute_change_reasons(
    *,
    timeline_item: dict[str, Any],
    speaker_key: str | None,
    ref_audio: str | None,
    voice_asset_fingerprint: str | None,
    tts_text: str | None,
    skip_tts: bool,
    generation_settings: dict[str, Any] | None,
    inline_tag: dict | None = None,
) -> dict[str, bool]:
    if not timeline_item or skip_tts:
        return {
            "character_changed": False,
            "voice_changed": False,
            "voice_asset_changed": False,
            "tts_changed": False,
            "generation_settings_changed": False,
        }

    voice_key_changed = timeline_item.get("ref_audio_snapshot") != ref_audio
    voice_asset_changed = _snapshot_voice_asset_fingerprint(timeline_item) != voice_asset_fingerprint
    return {
        "character_changed": timeline_item.get("speaker_key_snapshot") != speaker_key,
        "voice_changed": voice_key_changed or voice_asset_changed,
        "voice_asset_changed": voice_asset_changed,
        "tts_changed": any(
            [
                timeline_item.get("tts_text_snapshot") != tts_text,
                bool(timeline_item.get("skip_tts_snapshot", False)) != bool(skip_tts),
                ]
        ),
        "generation_settings_changed": is_generation_settings_changed(
            inline_tag=inline_tag,
            timeline_item=timeline_item,
            generation_settings=generation_settings,
        ),
    }


def resolve_generation_block_reason(
    *,
    content_kind: str | None,
    speaker_key: str | None,
    ref_audio: str | None,
    voice_contract_error: str | None,
    skip_tts: bool,
) -> str | None:
    if content_kind != "text":
        return "non_text"
    if skip_tts:
        return None
    if not speaker_key:
        return "missing_speaker"
    if not ref_audio:
        return "missing_voice"
    if voice_contract_error:
        return "invalid_voice_asset"
    return None


REGEN_STATUS_CATEGORIES = {"needs_regen", "missing_audio"}


def resolve_status_descriptor(
    *,
    has_timeline: bool,
    speaker_key: str | None,
    skip_tts: bool,
    stale: bool,
    has_segment_audio: bool,
    generation_settings_changed: bool,
) -> dict[str, str]:
    if skip_tts:
        return {
            "status_category": "skipped",
            "status_label": "스킵",
            "status_tone": "neutral",
        }
    if not speaker_key:
        return {
            "status_category": "unlabeled",
            "status_label": "미라벨",
            "status_tone": "neutral",
        }
    if not has_timeline:
        return {
            "status_category": "labeled",
            "status_label": "라벨됨",
            "status_tone": "info",
        }
    if stale:
        return {
            "status_category": "needs_regen",
            "status_label": "재생성 필요",
            "status_tone": "warning",
        }
    if not has_segment_audio:
        return {
            "status_category": "missing_audio",
            "status_label": "오디오 누락",
            "status_tone": "danger",
        }
    if generation_settings_changed:
        return {
            "status_category": "settings_changed",
            "status_label": "설정 다름",
            "status_tone": "info",
        }
    return {
        "status_category": "generated",
        "status_label": "생성됨",
        "status_tone": "success",
    }


def list_segment_audio_filenames(audio_segments_dir: Path) -> set[str]:
    """Snapshot the audio segment directory once so per-segment checks avoid syscalls."""
    try:
        return {entry.name for entry in os.scandir(audio_segments_dir)}
    except FileNotFoundError:
        return set()


def resolve_segment_audio_state(
    audio_segments_dir: Path,
    *,
    segment_uid: str | None,
    speaker_key: str | None,
    timeline_item: dict[str, Any],
    audio_filenames: set[str] | None = None,
) -> tuple[bool, str | None]:
    # Current labels alone cannot establish that a WAV belongs to a published utterance.
    if not timeline_item or timeline_item.get("skip_tts_snapshot"):
        return False, None
    generated_speaker = timeline_item.get("speaker_key_snapshot")
    if not generated_speaker or not segment_uid:
        return False, None
    filename = build_segment_audio_filename(segment_uid, generated_speaker)
    audio_path = audio_segments_dir / filename
    present = filename in audio_filenames if audio_filenames is not None else audio_path.is_file()
    return (True, str(audio_path)) if present else (False, None)


def segment_label_key(item: dict[str, Any]) -> str:
    if "segment_no" in item:
        return str(int(item["segment_no"]))
    return str(item["id"])


def read_speaker_label_map(book_id: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    for item in read_speaker_labels(book_id):
        if "segment_no" in item:
            labels[str(int(item["segment_no"]))] = item["speaker"]
        elif "id" in item:
            labels[str(item["id"])] = item["speaker"]
    return labels


def compose_labeled_tts_segments(
    segments: list[dict[str, Any]],
    labels: dict[str, str],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for item in segments:
        segment_no = item.get("segment_no")
        merged.append(
            {
                "segment_no": int(segment_no) if segment_no is not None else None,
                "segment_uid": item.get("segment_uid") or build_segment_uid(item),
                "content_kind": item.get("content_kind"),
                "text_kind": item.get("text_kind"),
                "chapter_uid": item.get("chapter_uid"),
                "chapter_index": item.get("chapter_index"),
                "chapter_title": item.get("chapter_title"),
                "chapter_href": item.get("chapter_href"),
                "text": item["text"],
                "tts": item.get("tts", {}),
                "ruby_annotations": item.get("ruby_annotations", []),
                "ruby_warnings": item.get("ruby_warnings", []),
                "path": item.get("path"),
                "block_index": item.get("block_index"),
                "sentence_index": item.get("sentence_index"),
                "text_start": item.get("text_start"),
                "text_end": item.get("text_end"),
                "speaker": labels.get(segment_label_key(item)),
            }
        )
    return merged


# Index fields only; voice snapshots are served with the selected segment's detail.
SEGMENT_STATUS_FIELDS = (
    "segment_no",
    "segment_uid",
    "text",
    "text_kind",
    "chapter_uid",
    "chapter_index",
    "chapter_title",
    "chapter_href",
    "path",
    "block_index",
    "sentence_index",
    "text_start",
    "text_end",
    "speaker",
    "speaker_key",
    "speaker_name",
    "ref_audio",
    "skip_tts",
    "pause_ms",
    "generated",
    "has_segment_audio",
    "duration_ms",
    "audio_segment_path",
    "stale",
    "needs_regen",
    "change_reasons",
    "generation_block_reason",
    "status_category",
    "status_label",
    "status_tone",
)


def compact_segment_status_item(item: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key in SEGMENT_STATUS_FIELDS:
        value = item.get(key)
        if value is None:
            continue
        if value is False:
            continue
        if key == "change_reasons" and isinstance(value, dict) and not any(bool(flag) for flag in value.values()):
            continue
        compact[key] = value
    return compact


def compact_segment_status_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [compact_segment_status_item(item) for item in items]


def parse_segment_filter(raw: str | None) -> set[str] | None:
    if raw is None:
        return None
    values = {item.strip() for item in raw.split(",") if item.strip()}
    return values or None


def _extract_segment_metadata(item: dict[str, Any]) -> dict[str, Any]:
    excluded_keys = {
        "segment_no",
        "segment_uid",
        "id",
        "text",
        "content_kind",
        "text_kind",
        "speaker",
        "source",
        "tts",
        "tts_text",
        "skip_tts",
        "pause_ms",
    }
    return {key: value for key, value in item.items() if key not in excluded_keys}


def build_segment_state_items(
    book_id: str,
    v2_segments: list[dict[str, Any]],
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: str | None = None,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
    generation_settings: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    paths = get_book_paths(book_id)
    base_by_segment_no = {
        int(item["segment_no"]): item
        for item in v2_segments
        if "segment_no" in item
    }
    labels = read_speaker_label_map(book_id)
    tags = read_inline_tags(book_id)
    global_rules, book_rules = resolve_tts_rules(book_id)
    prepared_tts_rules = prepare_tts_rule_application(global_rules, book_rules)
    character_cast_index = get_character_cast_index(book_id)
    timeline_uid_index = get_timeline_uid_index(book_id)
    speaker_filter = parse_segment_filter(speakers)
    kind_filter = parse_segment_filter(kinds)
    path_filter = (path or "").strip() or None
    items: list[dict[str, Any]] = []
    for segment in v2_segments:
        if segment.get("content_kind") != "text":
            continue
        segment_no = segment_number(segment)
        if segment_no is None:
            continue
        if start_segment_no is not None and segment_no < int(start_segment_no):
            continue
        if end_segment_no is not None and segment_no > int(end_segment_no):
            continue
        if path_filter and segment.get("path") != path_filter:
            continue
        if kind_filter and segment.get("text_kind") not in kind_filter:
            continue
        segment_key = segment_label_key(segment)
        speaker = labels.get(segment_key)
        if speaker_filter and speaker not in speaker_filter:
            continue
        segment_uid = str(segment.get("segment_uid") or build_segment_uid(segment))
        if only_unprocessed and segment_uid in timeline_uid_index:
            continue
        items.append(
            {
                "segment_no": segment_no,
                "segment_uid": segment_uid,
                "content_kind": segment.get("content_kind"),
                "text_kind": segment.get("text_kind"),
                "text": segment["text"],
                "path": segment.get("path"),
                "block_index": segment.get("block_index"),
                "sentence_index": segment.get("sentence_index"),
                "text_start": segment.get("text_start"),
                "text_end": segment.get("text_end"),
                "speaker": speaker,
            }
        )
    if offset:
        items = items[offset:]
    if limit is not None:
        items = items[:limit]

    state_items: list[dict[str, Any]] = []
    resolved_voice_cache: dict[str, tuple[dict[str, Any] | None, str | None]] = {}
    audio_filenames = list_segment_audio_filenames(paths.audio_segments_dir)
    for item in items:
        segment_no = int(item["segment_no"])
        segment_uid = str(item.get("segment_uid") or build_segment_uid(item))
        speaker = item.get("speaker")
        speaker_key = str(speaker) if speaker else None
        base_item = base_by_segment_no.get(segment_no, {})
        combined_item = {**base_item, **item, "speaker": speaker_key}
        tts_item = apply_prepared_tts_rules(
            combined_item,
            prepared_rules=prepared_tts_rules,
        )
        voice_entry = character_cast_index.get(speaker_key or "", {})
        current_ref_audio = voice_entry.get("ref_audio")
        current_speaker_name = voice_entry.get("name") or speaker_key
        current_voice_asset: dict[str, Any] | None = None
        voice_contract_error: str | None = None
        if current_ref_audio:
            cache_key = str(current_ref_audio)
            cached = resolved_voice_cache.get(cache_key)
            if cached is None:
                try:
                    cached = (resolve_reference_voice_asset(cache_key), None)
                except Exception as exc:
                    cached = (None, str(exc))
                resolved_voice_cache[cache_key] = cached
            current_voice_asset, voice_contract_error = cached
        current_voice_asset_fingerprint = (
            str(current_voice_asset.get("asset_fingerprint"))
            if current_voice_asset and current_voice_asset.get("asset_fingerprint")
            else None
        )
        timeline_item = timeline_uid_index.get(segment_uid) or {}
        voice_snapshot = timeline_item.get("voice_snapshot") if isinstance(timeline_item.get("voice_snapshot"), dict) else {}
        generated_speaker_key = timeline_item.get("speaker_key_snapshot")
        generated_speaker_name = timeline_item.get("speaker_name_snapshot") or generated_speaker_key
        generated_ref_audio = timeline_item.get("ref_audio_snapshot")
        has_segment_audio, audio_segment_path = resolve_segment_audio_state(
            paths.audio_segments_dir,
            segment_uid=segment_uid,
            speaker_key=speaker_key,
            timeline_item=timeline_item,
            audio_filenames=audio_filenames,
        )
        has_timeline = bool(timeline_item)
        current_tts_text = tts_item.get("tts_text")
        current_skip_tts = bool(tts_item.get("skip_tts", False))
        current_pause_ms = tts_item.get("pause_ms")
        inline_tag = tags.get(segment_uid)
        stale, needs_regen = compute_regen_state(
            inline_tag=inline_tag,
            timeline_item=timeline_item,
            speaker_key=speaker_key,
            ref_audio=current_ref_audio,
            voice_asset_fingerprint=current_voice_asset_fingerprint,
            tts_text=current_tts_text,
            skip_tts=current_skip_tts,
            generation_settings=generation_settings,
            has_segment_audio=has_segment_audio,
        )
        change_reasons = compute_change_reasons(
            inline_tag=inline_tag,
            timeline_item=timeline_item,
            speaker_key=speaker_key,
            ref_audio=current_ref_audio,
            voice_asset_fingerprint=current_voice_asset_fingerprint,
            tts_text=current_tts_text,
            skip_tts=current_skip_tts,
            generation_settings=generation_settings,
        )
        generation_block_reason = resolve_generation_block_reason(
            content_kind=item.get("content_kind"),
            speaker_key=speaker_key,
            ref_audio=current_ref_audio,
            voice_contract_error=voice_contract_error,
            skip_tts=current_skip_tts,
        )
        status_descriptor = resolve_status_descriptor(
            has_timeline=has_timeline,
            speaker_key=speaker_key,
            skip_tts=current_skip_tts,
            stale=stale,
            has_segment_audio=has_segment_audio,
            generation_settings_changed=bool(change_reasons.get("generation_settings_changed", False)),
        )
        state_items.append(
            {
                "segment_no": segment_no,
                "segment_uid": segment_uid,
                "content_kind": item.get("content_kind"),
                "text": item["text"],
                "tts_text": current_tts_text,
                "text_kind": item.get("text_kind"),
                "chapter_uid": base_item.get("chapter_uid", item.get("chapter_uid")),
                "chapter_index": base_item.get("chapter_index", item.get("chapter_index")),
                "chapter_title": base_item.get("chapter_title", item.get("chapter_title")),
                "chapter_href": base_item.get("chapter_href", item.get("chapter_href")),
                "path": base_item.get("path", item.get("path")),
                "block_index": base_item.get("block_index", item.get("block_index")),
                "sentence_index": base_item.get("sentence_index", item.get("sentence_index")),
                "text_start": base_item.get("text_start", item.get("text_start")),
                "text_end": base_item.get("text_end", item.get("text_end")),
                "speaker": speaker_key,
                "speaker_key": speaker_key,
                "speaker_name": generated_speaker_name if has_timeline else current_speaker_name,
                "ref_audio": generated_ref_audio if has_timeline else current_ref_audio,
                "generated_speaker_key": generated_speaker_key,
                "generated_speaker_name": generated_speaker_name,
                "generated_ref_audio": generated_ref_audio,
                "generated_voice": voice_snapshot or None,
                "current_speaker_key": speaker_key,
                "current_speaker_name": current_speaker_name,
                "current_ref_audio": current_ref_audio,
                "current_voice_asset": (
                    {
                        "voice_key": current_voice_asset.get("voice_key"),
                        "asset_revision": current_voice_asset.get("asset_revision"),
                        "asset_fingerprint": current_voice_asset.get("asset_fingerprint"),
                        "clip_count": len(current_voice_asset.get("reference_clips") or []),
                        "raw_reference_seconds": current_voice_asset.get("raw_reference_seconds"),
                    }
                    if current_voice_asset
                    else None
                ),
                "skip_tts": current_skip_tts,
                "pause_ms": current_pause_ms,
                "generated": has_timeline,
                **({"synthesis_group": timeline_item["synthesis_group"]} if timeline_item.get("synthesis_group") else {}),
                "has_segment_audio": has_segment_audio,
                "duration_ms": timeline_item.get("duration_ms"),
                "audio_segment_path": audio_segment_path,
                "last_generated_at": timeline_item.get("generated_at"),
                "stale": stale,
                "needs_regen": needs_regen,
                "change_reasons": change_reasons,
                "generatable": generation_block_reason is None,
                "generation_block_reason": generation_block_reason,
                **status_descriptor,
                "metadata": {
                    **_extract_segment_metadata(base_item),
                    "duration_ms": timeline_item.get("duration_ms"),
                },
            }
        )
    return state_items
