"""Produce one ordered chapter boundary list for reading and audio generation."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from fastapi import HTTPException

CHAPTER_SCHEMA_VERSION = 1
ILLUSTRATION_TITLE = re.compile(r"【図版】|見取[り]?図|見取り図|略図|地図|間取り|人物相関|口絵|イラスト|挿絵")
_CHARACTERS = {"登場人物", "主な登場人物", "主要登場人物", "登場人物紹介"}


def build_chapters(spine: list[dict], toc: list[dict], previous_uids: dict[str, str]) -> tuple[list[dict], list[dict]]:
    by_path = {item["path"]: item for item in spine}
    order = {item["path"]: index for index, item in enumerate(spine)}
    boundaries: dict[tuple[int, int], dict] = {}
    diagnostics = []

    def position(entry: dict) -> tuple[int, int]:
        return order[entry["path"]], entry["block_index"]

    for entry in toc:
        item = by_path.get(entry["path"])
        if item is None:
            diagnostics.append({"code": "toc_target_outside_spine", "href": entry["href"]})
            continue
        anchor = entry.get("anchor", "")
        if anchor and anchor not in item["anchor_blocks"]:
            diagnostics.append({"code": "chapter_anchor_missing", "href": entry["href"]})
            if item["include_in_segments"] and item["blocks"]:
                raise HTTPException(status_code=422, detail={
                    "code": "epub_chapter_anchor_missing", "href": entry["href"],
                    "message": f"EPUB 목차가 존재하지 않는 본문 위치를 가리킵니다: {entry['href']}",
                })
            continue
        if not item["include_in_segments"]:
            continue
        if ILLUSTRATION_TITLE.search(entry["title"]) and all(b["content_kind"] == "image" for b in item["blocks"]):
            continue
        block_index = 0
        if anchor:
            block_index = item["anchor_blocks"][anchor]
        chapter = {**entry, "block_index": block_index, "source": "toc"}
        boundaries.setdefault(position(chapter), chapter)

    # A nonempty TOC may list only volumes/colophon. First-level and second-level
    # headings supplement it; arbitrary XHTML filenames/titles never split prose.
    toc_paths = {c["path"] for c in boundaries.values()}
    for item in spine:
        if not item["include_in_segments"]:
            continue
        first_text = next((b for b in item["blocks"] if b["content_kind"] == "text"), None)
        if first_text is None:
            continue
        title = first_text["text"]
        is_characters = re.sub(r"\s+", "", title) in _CHARACTERS
        if item["path"] not in toc_paths and (is_characters or (first_text.get("heading_level") or 99) <= 2):
            chapter = {"path": item["path"], "href": item["path"], "anchor": "", "title": title,
                       "block_index": 0, "source": "spine_heading"}
            boundaries[position(chapter)] = chapter

    # Preserve unlisted narrative lead-ins as a real, selectable audio chapter.
    first_body = next((s for s in spine if s["include_in_segments"] and any(b["content_kind"] == "text" for b in s["blocks"])), None)
    first_point = (order[first_body["path"]], next(b["block_index"] for b in first_body["blocks"] if b["content_kind"] == "text")) if first_body else None
    if first_point is not None and (not boundaries or first_point < min(boundaries)):
        chapter = {"path": first_body["path"], "href": first_body["path"], "anchor": "", "block_index": 0,
                   "title": "앞부분" if boundaries else "본문", "source": "unlisted_body"}
        boundaries[position(chapter)] = chapter

    chapters = []
    for index, (_, entry) in enumerate(sorted(boundaries.items()), start=1):
        href = entry["href"]
        # Stable source identity: adding an earlier chapter must not rename others.
        uid = previous_uids.get(href) or "ch_" + hashlib.sha1(href.encode("utf-8")).hexdigest()[:12]
        chapters.append({**entry, "index": index, "chapter_uid": uid})
    return chapters, diagnostics


def build_block_chapter_lookup(model: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    if model.get("chapter_schema_version") != CHAPTER_SCHEMA_VERSION:
        raise ValueError("Chapter schema is outdated; rebuild the document before segmentizing")
    chapters = iter(c for c in model["reader_chapters"] if "chapter_uid" in c)
    upcoming = next(chapters, None)
    current = None
    lookup = {}
    order = {s["path"]: index for index, s in enumerate(model["spine"])}
    for spine in model["spine"]:
        for block in spine["blocks"]:
            point = (order[spine["path"]], block["block_index"])
            while upcoming is not None and (order[upcoming["path"]], upcoming["block_index"]) <= point:
                current = upcoming
                upcoming = next(chapters, None)
            if spine["include_in_segments"] and block["content_kind"] == "text":
                if current is None:
                    raise ValueError(f"Text has no chapter: {spine['path']}:{block['block_index']}")
                lookup[(spine["path"], block["block_index"])] = {
                    "chapter_uid": current["chapter_uid"], "chapter_index": current["index"],
                    "chapter_title": current["title"], "chapter_href": current["href"],
                }
    return lookup
