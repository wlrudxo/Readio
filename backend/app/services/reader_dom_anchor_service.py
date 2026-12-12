from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from .epub_dom_utils import (
    TEXT_BLOCK_TAGS,
    contains_nested_text_block as _contains_nested_text_block,
    visible_text_slots,
    local_name as _local_name,
    looks_like_media_block as _looks_like_media_anchor,
    strip_element_namespaces as _strip_element_namespaces,
)

from .ruby_annotation_service import document_text_offsets, normalize_document_text

READER_SEGMENT_ANCHOR_CLASS = "reader-segment-anchor"


def build_segments_by_path_block_index(segment_items: list[dict] | object) -> dict[str, dict[int, list[dict[str, object]]]]:
    if not isinstance(segment_items, list):
        return {}

    grouped: dict[str, dict[int, list[dict[str, object]]]] = {}
    for item in segment_items:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        block_index = item.get("block_index")
        segment_no = item.get("segment_no")
        text_start = item.get("text_start")
        if not path or block_index is None or segment_no is None or text_start is None:
            continue
        try:
            normalized_block_index = int(block_index)
            int(segment_no)
            int(text_start)
        except (TypeError, ValueError):
            continue
        block_segments = grouped.setdefault(path, {}).setdefault(normalized_block_index, [])
        block_segments.append(item)

    for path_blocks in grouped.values():
        for block_segments in path_blocks.values():
            block_segments.sort(key=lambda segment: int(segment.get("segment_no") or 0))
    return grouped


def extract_body_inner_html(raw: str) -> str:
    match = re.search(r"(?is)<body\b[^>]*>(.*)</body>", raw)
    if match:
        return match.group(1).strip()
    return raw.strip()


def _serialize_body_inner_html(body: ET.Element) -> str:
    parts: list[str] = []
    if body.text:
        parts.append(body.text)
    for child in list(body):
        parts.append(ET.tostring(child, encoding="unicode", method="html"))
    return "".join(parts).strip()


def _set_reader_segment_anchor(
    node: ET.Element,
    block_index: int,
    first_segment_by_block_index: dict[int, dict[str, object]] | None,
) -> None:
    if not first_segment_by_block_index:
        return
    segment = first_segment_by_block_index.get(block_index)
    if not segment:
        return
    segment_no = segment.get("segment_no")
    if segment_no is None:
        return
    node.set("data-reader-segment-no", str(int(segment_no)))
    segment_uid = str(segment.get("segment_uid") or "").strip()
    if segment_uid:
        node.set("data-reader-segment-uid", segment_uid)


def _build_reader_segment_anchor(segment: dict[str, object]) -> ET.Element | None:
    segment_no = segment.get("segment_no")
    if segment_no is None:
        return None
    try:
        normalized_segment_no = int(segment_no)
    except (TypeError, ValueError):
        return None
    anchor = ET.Element(
        "span",
        {
            "class": READER_SEGMENT_ANCHOR_CLASS,
            "data-reader-segment-no": str(normalized_segment_no),
            "aria-hidden": "true",
        },
    )
    segment_uid = str(segment.get("segment_uid") or "").strip()
    if segment_uid:
        anchor.set("data-reader-segment-uid", segment_uid)
    return anchor


def _collect_text_slots(block: ET.Element) -> list[dict[str, object]]:
    slots: list[dict[str, object]] = []
    cursor = 0

    for owner, parent, attr_name, text in visible_text_slots(block):
        slots.append({
            "owner": owner, "parent": parent, "attr": attr_name, "text": text,
            "start": cursor, "end": cursor + len(text),
        })
        cursor += len(text)
    return slots


def _insert_markers_into_text_slot(slot: dict[str, object], markers: list[tuple[int, ET.Element]]) -> None:
    if not markers:
        return
    owner = slot["owner"]
    text = str(slot["text"])
    attr_name = str(slot["attr"])
    normalized_markers = sorted(
        [
            (max(0, min(len(text), int(offset))), marker)
            for offset, marker in markers
        ],
        key=lambda item: item[0],
    )

    chunks: list[str] = []
    cursor = 0
    for offset, _marker in normalized_markers:
        chunks.append(text[cursor:offset])
        cursor = offset
    chunks.append(text[cursor:])

    if attr_name == "text":
        assert isinstance(owner, ET.Element)
        owner.text = chunks[0]
        insert_index = 0
        for marker_index, (_offset, marker) in enumerate(normalized_markers):
            marker.tail = chunks[marker_index + 1]
            owner.insert(insert_index, marker)
            insert_index += 1
        return

    parent = slot.get("parent")
    if not isinstance(owner, ET.Element) or not isinstance(parent, ET.Element):
        return
    if attr_name == "alt":
        # A gaiji image is one DOM element even when its alt contains multiple characters.
        index = list(parent).index(owner)
        for offset, (_, marker) in enumerate(normalized_markers):
            parent.insert(index + offset, marker)
        return
    owner.tail = chunks[0]
    insert_index = list(parent).index(owner) + 1
    for marker_index, (_offset, marker) in enumerate(normalized_markers):
        marker.tail = chunks[marker_index + 1]
        parent.insert(insert_index, marker)
        insert_index += 1


def _insert_reader_segment_markers(
    slots: list[dict[str, object]],
    full_text: str,
    segments: list[dict[str, object]] | None,
) -> None:
    if not segments:
        return
    offsets = document_text_offsets(full_text)
    markers_by_slot_index: dict[int, list[tuple[int, ET.Element]]] = {}
    seen_segment_nos: set[int] = set()

    for segment in sorted(segments, key=lambda item: int(item.get("segment_no") or 0)):
        segment_no = segment.get("segment_no")
        text_start = segment.get("text_start")
        if segment_no is None or text_start is None:
            continue
        try:
            normalized_segment_no = int(segment_no)
            marker_position = offsets[int(text_start)]
        except (TypeError, ValueError):
            continue
        if normalized_segment_no in seen_segment_nos:
            continue
        marker = _build_reader_segment_anchor(segment)
        if marker is None:
            continue
        for slot_index, slot in enumerate(slots):
            slot_start = int(slot["start"])
            slot_end = int(slot["end"])
            if slot_start <= marker_position < slot_end:
                markers_by_slot_index.setdefault(slot_index, []).append((marker_position - slot_start, marker))
                seen_segment_nos.add(normalized_segment_no)
                break

    for slot_index in sorted(markers_by_slot_index, reverse=True):
        _insert_markers_into_text_slot(slots[slot_index], markers_by_slot_index[slot_index])


def build_reader_body_html(
    raw: str,
    first_segment_by_block_index: dict[int, dict[str, object]] | None = None,
    segments_by_block_index: dict[int, list[dict[str, object]]] | None = None,
) -> str:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return extract_body_inner_html(raw)

    body = None
    for node in root.iter():
        if _local_name(str(node.tag)) == "body":
            body = node
            break

    if body is None:
        return extract_body_inner_html(raw)

    # Styles are collected and scoped by ReaderStyles, including body-local CSS.
    for parent in body.iter():
        for child in list(parent):
            if _local_name(str(child.tag)) == "style" or (
                _local_name(str(child.tag)) == "link" and "stylesheet" in child.get("rel", "").split()
            ):
                parent.remove(child)

    block_index = 0
    for node in body.iter():
        tag = _local_name(str(node.tag))
        if tag in TEXT_BLOCK_TAGS:
            if _contains_nested_text_block(node):
                continue
            slots = _collect_text_slots(node)
            full_text = "".join(slot["text"] for slot in slots)
            if normalize_document_text(full_text):
                block_index += 1
                node.set("data-reader-block-index", str(block_index))
                _insert_reader_segment_markers(
                    slots, full_text,
                    segments_by_block_index.get(block_index, []) if segments_by_block_index else [],
                )
            continue
        if _looks_like_media_anchor(node):
            block_index += 1
            node.set("data-reader-block-index", str(block_index))
            _set_reader_segment_anchor(node, block_index, first_segment_by_block_index)

    _strip_element_namespaces(body)
    return _serialize_body_inner_html(body)


def count_reader_segment_anchors(body_html: str) -> int:
    return body_html.count("data-reader-segment-no=")
