"""Freeze selected chapters for the existing reader, preserving DOM anchors."""
from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
from typing import Any

from .reader_navigation_service import build_reader_navigation_maps


class _ChapterHTML(HTMLParser):
    def __init__(self, included_ranges: list[tuple[int, int | None]]):
        super().__init__(convert_charrefs=False)
        self.included_ranges = included_ranges
        self.depth = 0
        self.output: list[str] = []

    def includes(self, block: str | None) -> bool:
        return block is None or any(
            start <= int(block) and (end is None or int(block) < end)
            for start, end in self.included_ranges
        )

    def handle_starttag(self, tag, attrs):
        void = tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
        block = dict(attrs).get("data-reader-block-index")
        if self.depth or not self.includes(block):
            if not void:
                self.depth += 1
        else:
            self.output.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        block = dict(attrs).get("data-reader-block-index")
        if not self.depth and self.includes(block):
            self.output.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= 1
        else:
            self.output.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.depth:
            self.output.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def freeze_reader_chapters(reader: dict[str, Any], chapters: list[dict[str, Any]]) -> dict[str, Any]:
    frozen = deepcopy(reader)
    selected_uids = {item["segment_uid"] for chapter in chapters for item in chapter["items"]}
    full_index = reader["segment_uid_index"]
    selected_index = {uid: full_index[uid] for uid in selected_uids}
    selected_blocks = {(item["path"], item["blockIndex"]) for item in selected_index.values()}
    excluded_blocks = {(item["path"], item["blockIndex"]) for uid, item in full_index.items() if uid not in selected_uids}
    if selected_blocks & excluded_blocks:
        raise ValueError("A package chapter boundary splits a reader block")
    # Media has no TTS segment. Use the same canonical chapter boundaries as
    # the project reader, including chapters sharing an XHTML file.
    spine_paths = reader["spine_paths"]
    order = {path: index for index, path in enumerate(spine_paths)}
    source_chapters = sorted(frozen["chapters"], key=lambda chapter: (order[chapter["path"]], chapter["block_index"]))
    chapters_by_uid = {chapter["chapter_uid"]: chapter for chapter in source_chapters if "chapter_uid" in chapter}
    selected_chapters = {chapter["chapter_uid"] for chapter in chapters}
    ranges_by_path: dict[str, list[tuple[int, int | None]]] = {}
    for index, chapter in enumerate(source_chapters):
        if chapter.get("chapter_uid") not in selected_chapters:
            continue
        start = (order[chapter["path"]], chapter["block_index"])
        following = source_chapters[index + 1] if index + 1 < len(source_chapters) else None
        end = (order[following["path"]], following["block_index"]) if following else (len(spine_paths), 0)
        for spine_index in range(start[0], min(end[0] + 1, len(spine_paths))):
            lower = start[1] if spine_index == start[0] else 0
            upper = end[1] if spine_index == end[0] else None
            if upper == 0:
                continue
            ranges_by_path.setdefault(spine_paths[spine_index], []).append((lower, upper))
    sections = []
    for section in frozen["sections"]:
        if section["path"] not in ranges_by_path:
            continue
        parser = _ChapterHTML(ranges_by_path[section["path"]])
        parser.feed(section["html"])
        section["html"] = "".join(parser.output)
        section["text_preview"] = ""
        sections.append(section)
    frozen["sections"] = sections
    frozen["spine_paths"] = [section["path"] for section in sections]
    frozen["segment_uid_index"] = selected_index
    frozen["segment_no_index"] = {
        str(item["segmentNo"]): {**item, "segmentUid": uid} for uid, item in selected_index.items()
    }
    index_by_no = frozen["segment_no_index"]
    frozen["spine_boundaries"] = build_reader_navigation_maps(
        spine_paths=frozen["spine_paths"],
        segment_items=[{"segment_no": item["segmentNo"], "segment_uid": uid, "path": item["path"],
                        "block_index": item["blockIndex"], "content_kind": "text"}
                       for uid, item in selected_index.items()],
    )["spine_boundaries"]
    frozen["chapters"] = []
    for chapter in chapters:
        source = chapters_by_uid[chapter["chapter_uid"]]
        segment_range = dict.fromkeys(("start_segment_no", "end_segment_no", "start_text_segment_no", "end_text_segment_no"))
        if chapter["items"]:
            first, last = chapter["items"][0], chapter["items"][-1]
            segment_range = {"start_segment_no": first["segment_no"], "end_segment_no": last["segment_no"],
                             "start_text_segment_no": first["segment_no"], "end_text_segment_no": last["segment_no"]}
        frozen["chapters"].append({
            **source,
            "preview": "", "char_count": sum(len(item["text"]) for item in chapter["items"]),
            "range": segment_range, "label_range": segment_range,
        })
    first_chapter = frozen["chapters"][0]
    frozen["initial_navigation"] = first_chapter["navigation"]
    numbers = sorted(int(number) for number in index_by_no)
    frozen["document_segment_range"] = {
        "start_segment_no": numbers[0], "end_segment_no": numbers[-1],
        "start_text_segment_no": numbers[0], "end_text_segment_no": numbers[-1],
    } if numbers else dict.fromkeys(("start_segment_no", "end_segment_no", "start_text_segment_no", "end_text_segment_no"))
    for key in ("_cache_version", "_source_mtimes", "project_revision"):
        frozen.pop(key, None)
    return frozen
