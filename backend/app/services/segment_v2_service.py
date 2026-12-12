from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from .epub_chapter_service import build_block_chapter_lookup
from .project_service import get_book_paths, load_book
from .segmentation_ruleset_service import load_segmentation_settings, write_segment_manifest
from .segment_identity_service import build_segment_uid
from .segment_override_service import apply_segment_overrides, read_segment_overrides
from .text_segmentation_service import guess_text_kind, split_sentences
from ..utils.files import read_json
from ..utils.jsonl import read_jsonl, write_jsonl


def _text_override(item: dict[str, Any]) -> str | None:
    return item["tts"]["text_override"] if "tts" in item else item.get("tts_text_override")


def build_v2_segments(
    book_id: str,
    *,
    save: bool = True,
    model: dict[str, Any] | None = None,
    previous_segments: list[dict[str, Any]] | None = None,
    segment_overrides: dict[str, Any] | None = None,
    segmentation_settings: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    load_book(book_id)
    paths = get_book_paths(book_id)
    model = model or read_json(paths.document_model_json)

    items: list[dict[str, Any]] = []
    segment_no = 1
    chapter_lookup = build_block_chapter_lookup(model)
    segment_override_payload = (
        segment_overrides
        if isinstance(segment_overrides, dict)
        else read_segment_overrides(book_id)
    )
    segment_override_items = segment_override_payload.get("splits", [])
    missing_blocks = {
        (split["source"]["path"], split["source"]["block_index"]): split
        for split in segment_override_items
    }
    if segmentation_settings is None:
        segmentation_settings = load_segmentation_settings(book_id)

    for spine_item in model.get("spine", []):
        if not isinstance(spine_item, dict) or not spine_item.get("include_in_segments"):
            continue
        path = str(spine_item.get("path") or "").strip()

        for block in spine_item.get("blocks", []):
            if not isinstance(block, dict) or block.get("content_kind") != "text":
                continue
            block_text = str(block.get("text") or "").strip()
            if not block_text:
                continue
            missing_blocks.pop((path, block["block_index"]), None)
            chapter = chapter_lookup[(path, block["block_index"])]
            sentences = apply_segment_overrides(
                book_id,
                path=path,
                block_index=int(block["block_index"]),
                block_text=block_text,
                segments=split_sentences(
                    block_text, split_double_quotes=segmentation_settings["split_double_quotes"],
                ),
                overrides=segment_override_items,
            )
            for sentence_index, sentence in enumerate(sentences, start=1):
                text = str(sentence.get("text") or "").strip()
                if not text:
                    continue
                text_start = int(sentence["text_start"])
                text_end = int(sentence["text_end"])
                text_kind = str(block.get("text_kind") or "").strip() or guess_text_kind(text)
                if text_kind == "body":
                    text_kind = guess_text_kind(text)
                item = {
                    "segment_no": segment_no,
                    "text": text,
                    "text_kind": text_kind,
                    "source": {
                        "path": path,
                        "block_index": int(block["block_index"]),
                        "sentence_index": sentence_index,
                        "text_start": text_start,
                        "text_end": text_end,
                    },
                    "chapter_uid": chapter["chapter_uid"],
                }
                item["segment_uid"] = build_segment_uid(item)
                items.append(item)
                segment_no += 1

    if missing_blocks:
        missing = next(iter(missing_blocks.values()))
        raise HTTPException(status_code=409, detail={
            "message": "segment split override source block no longer exists",
            "override_id": missing.get("id"),
            "source": missing["source"],
        })
    if not items:
        raise HTTPException(
            status_code=422,
            detail="EPUB에 낭독할 본문 텍스트가 없습니다. 이미지로만 된 책(스캔본·고정 레이아웃)일 수 있습니다.",
        )

    overrides_by_uid = {
        item["segment_uid"]: override
        for item in previous_segments or [] if (override := _text_override(item)) is not None
    }
    for item in items:
        if item["segment_uid"] in overrides_by_uid:
            item["tts_text_override"] = overrides_by_uid[item["segment_uid"]]

    if save:
        write_jsonl(paths.segments_jsonl, stored_segments(items))
        write_segment_manifest(
            book_id,
            segments=items,
            document_model=model,
            segment_overrides=segment_override_payload,
            segmentation_settings=segmentation_settings,
        )
    return hydrate_segments(items, model)


STORED_SEGMENT_FIELDS = ("segment_no", "segment_uid", "text", "text_kind", "source", "chapter_uid")


def stored_segments(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Inverse of hydrate_segments: keep only fields that cannot be derived."""
    stored = []
    for item in items:
        entry = {key: item[key] for key in STORED_SEGMENT_FIELDS}
        override = _text_override(item)
        if override is not None:
            entry["tts_text_override"] = override
        stored.append(entry)
    return stored


def read_segments(paths) -> list[dict[str, Any]]:
    return hydrate_segments(read_jsonl(paths.segments_jsonl), read_json(paths.document_model_json))


def hydrate_segments(stored: list[dict[str, Any]], document_model: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand stored segments with values derived from their chapter and text kind."""
    chapters = {chapter["chapter_uid"]: chapter for chapter in document_model["reader_chapters"] if "chapter_uid" in chapter}
    hydrated = []
    for item in stored:
        chapter = chapters[item["chapter_uid"]]
        hydrated.append({
            **{key: value for key, value in item.items() if key != "tts_text_override"},
            "content_kind": "text",
            "chapter_index": chapter["index"],
            "chapter_title": chapter["title"],
            "chapter_href": chapter["href"],
            "tts": {"skip": item["text_kind"] == "scene_break", "text_override": item.get("tts_text_override")},
        })
    return hydrated
