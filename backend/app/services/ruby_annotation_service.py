"""Ruby extraction and projection; all coordinates refer to canonical text."""
from __future__ import annotations

import html
import posixpath
import re
from copy import deepcopy
from html.parser import HTMLParser
from typing import Any
from xml.etree import ElementTree as ET

from .epub_dom_utils import SKIP_TEXT_TAGS, is_gaiji_image, local_name

RUBY_SCHEMA_VERSION = 2  # 2: gaiji-image bases and alt-less gaiji gaps
KANA = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ・]+")  # ・ joins katakana compounds (ブッシュ・ローズ)


class _StoredBlockParser(HTMLParser):
    """Read the producer's HTML serialization, including unclosed void tags."""
    void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.builder = ET.TreeBuilder()
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.builder.start(tag, {key: value or "" for key, value in attrs})
        if tag in self.void_tags:
            self.builder.end(tag)
        else:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.void_tags:
            return
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("Mismatched stored HTML tag")
        self.builder.end(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void_tags:
            self.handle_endtag(tag)

    def handle_data(self, data):
        self.builder.data(data)


def _parse_stored_block(markup: str) -> ET.Element:
    parser = _StoredBlockParser()
    parser.feed(markup)
    parser.close()
    if parser.stack:
        raise ValueError("Unclosed stored HTML tag")
    return parser.builder.close()


def normalize_document_text(text: str) -> str:
    text = html.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", text).strip()


def document_text_offsets(raw: str) -> list[int]:
    """Map each normalized character back to its first source character."""
    decoded = html.unescape(raw)
    positions = range(len(raw))
    if decoded != raw:
        positions = []
        cursor = 0
        for match in re.finditer(r"&(?:#(?:[xX][0-9a-fA-F]+|[0-9]+)|[a-zA-Z0-9]+);?", raw):
            entity = html.unescape(match[0])
            if entity != match[0]:
                positions.extend(range(cursor, match.start()))
                positions.extend([match.start()] * len(entity))
                cursor = match.end()
        positions.extend(range(cursor, len(raw)))
    left = len(decoded) - len(decoded.lstrip())
    return [
        positions[left + match.start()]
        for match in re.finditer(r"[ \t]+|\r\n|.", decoded.strip(), re.DOTALL)
    ]


def extract_ruby_annotations(node: ET.Element, canonical_text: str) -> dict[str, Any]:
    parts: list[str] = []
    ranges: list[tuple[int, int, ET.Element]] = []
    gaps: list[tuple[int, str]] = []  # alt-less gaiji images outside ruby: (raw position, src)
    length = 0
    ruby_depth = 0

    def append(text: str | None) -> None:
        nonlocal length
        if text:
            parts.append(text)
            length += len(text)

    def visit(current: ET.Element) -> None:
        nonlocal ruby_depth
        tag = local_name(current.tag)
        if tag in SKIP_TEXT_TAGS:
            return
        if is_gaiji_image(current):
            if not current.get("alt") and not ruby_depth:
                gaps.append((length, str(current.get("src") or "")))
            append(current.get("alt"))
            return
        start = length
        ruby_depth += tag == "ruby"
        append(current.text)
        for child in current:
            visit(child)
            append(child.tail)
        ruby_depth -= tag == "ruby"
        if tag == "ruby":
            ranges.append((start, length, current))

    visit(node)
    raw = "".join(parts)
    warnings: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    if normalize_document_text(raw) != canonical_text:
        return {"ruby_annotations": [], "ruby_warnings": [{"code": "canonical_text_mismatch"}]}
    for start, end, ruby in sorted(ranges, key=lambda value: (value[0], -value[1])):
        # A sentinel prevents strip() from dropping a real separator at the boundary.
        left = normalize_document_text(raw[:start] + "\ufffc")[:-1]
        right = normalize_document_text("\ufffc" + raw[end:])[1:]
        text_start, text_end = len(left), len(canonical_text) - len(right)
        base = normalize_document_text(raw[start:end])
        children = list(ruby)
        readings = [child for child in children if local_name(child.tag) == "rt"]
        reading_raw = "".join("".join(rt.itertext()).strip() for rt in readings)
        # Some EPUBs pad kana readings with (full-width) spaces: 義姉 → ね　え. Glosses keep their spaces.
        if KANA.fullmatch(compact := re.sub(r"\s", "", reading_raw)):
            reading_raw = compact
        # An alt-less gaiji image is a base character the text cannot carry; its reading still applies.
        gaiji = [node for node in ruby.iter() if is_gaiji_image(node) and not node.get("alt")]
        pending_base = str(ruby.text or "")
        paired = True
        for child in children:
            tag = local_name(child.tag)
            if tag == "rt":
                if not pending_base.strip() or not "".join(child.itertext()).strip():
                    paired = False
                pending_base = ""
            elif tag != "rp":
                pending_base += "".join(child.itertext()) + "￼" * sum(
                    1 for node in child.iter() if node in gaiji)
            pending_base += str(child.tail or "")
        paired = paired and not pending_base.strip()
        reason = None
        if not readings:
            reason = "missing_rt"
        elif not paired:
            reason = "unpaired_ruby_base"
        elif any(local_name(child.tag) in {"ruby", "rtc"} for child in ruby.iter() if child is not ruby):
            reason = "unsupported_ruby_structure"
        # Kobo EPUBs wrap each ruby base in <span class="koboSpan">; a span is just a base.
        elif any(local_name(child.tag) not in {"rb", "rt", "rp", "span"} and child not in gaiji for child in children):
            reason = "unsupported_ruby_structure"
        elif not base and gaiji and text_start == text_end:
            pass  # The whole base is gaiji: a zero-width annotation at its position.
        elif not base or text_start >= text_end or canonical_text[text_start:text_end] != base:
            reason = "ruby_range_mismatch"
        elif any(a["text_end"] > text_start for a in annotations):
            reason = "overlapping_ruby"
        kind = "pronunciation"
        classes = " ".join(str(n.get("class") or "").lower() for n in ruby.iter())
        if reason:
            kind = "unsupported"
        elif any(token in classes for token in ("sesame", "emphasis", "boten")) or re.fullmatch(r"[・･●•﹅﹆]+", reading_raw):
            kind = "emphasis"
        elif reading_raw == base:
            kind = "identical"
        elif not KANA.fullmatch(reading_raw):
            kind = "unclassified"
            reason = "non_kana_reading"
        if reason:
            warnings.append({"code": reason, "base": base, "reading_raw": reading_raw, "text_start": text_start})
        annotations.append({"text_start": text_start, "text_end": text_end, "base": base,
                            "reading_raw": reading_raw, "kind": kind, **({"gaiji": True} if gaiji else {})})
    # A gap is a zero-width `gaiji` annotation; a book's gaiji text map fills it for TTS.
    for position, src in gaps:
        at = min(len(normalize_document_text(raw[:position] + "￼")) - 1, len(canonical_text))
        annotations.append({"text_start": at, "text_end": at, "base": "", "reading_raw": "",
                            "kind": "gaiji", "src": src})
    annotations.sort(key=lambda a: (a["text_start"], a["text_end"]))
    return {"ruby_annotations": annotations, "ruby_warnings": warnings}


def enrich_document_ruby(model: dict[str, Any]) -> dict[str, Any]:
    """Explicit preparation/preview of old models using the same producer parser."""
    result = deepcopy(model)
    for spine in result.get("spine", []):
        for block in spine.get("blocks", []):
            if block.get("content_kind") != "text":
                continue
            try:
                node = _parse_stored_block(str(block.get("html") or ""))
                block.update(extract_ruby_annotations(node, block["text"]))
            except (ET.ParseError, ValueError, AssertionError):
                block.update(ruby_annotations=[], ruby_warnings=[{"code": "invalid_block_html"}])
    result["ruby_schema_version"] = RUBY_SCHEMA_VERSION
    return result


def project_segment_ruby(items: list[dict[str, Any]], model: dict[str, Any]) -> list[dict[str, Any]]:
    blocks = {(spine.get("path"), block.get("block_index")): block
              for spine in model.get("spine", []) for block in spine.get("blocks", [])}
    result = []
    for item in items:
        source = item.get("source") or item
        block = blocks.get((source.get("path"), source.get("block_index")), {})
        start, end = source.get("text_start"), source.get("text_end")
        block_end = len(block.get("text", ""))

        def inside(a: int, b: int) -> bool:
            # A zero-width (gaiji-only) ruby belongs to the segment it starts, or to the block's last one.
            return start <= a < end or a == b == end == block_end if a == b else a < end and b > start

        # Block warnings belong to the segment holding their position; positionless ones go to every segment.
        warnings = [warning for warning in block.get("ruby_warnings", [])
                    if "text_start" not in warning or not isinstance(start, int)
                    or inside(warning["text_start"], warning["text_start"])]
        annotations = []
        for annotation in block.get("ruby_annotations", []):
            a, b = annotation["text_start"], annotation["text_end"]
            if not isinstance(start, int) or not isinstance(end, int) or not inside(a, b):
                continue
            if a < start or b > end:
                warnings.append({"code": "ruby_crosses_segment_boundary", "base": annotation["base"]})
                continue
            if item["text"][a-start:b-start] != annotation["base"]:
                warnings.append({"code": "segment_ruby_range_mismatch", "base": annotation["base"]})
                continue
            if annotation["kind"] == "gaiji":
                # Map keys are EPUB paths relative to the spine directory, not to each XHTML file.
                annotation = {**annotation, "src": posixpath.normpath(
                    posixpath.join(posixpath.dirname(str(source.get("path"))), annotation["src"]))}
            annotations.append({**annotation, "text_start": a-start, "text_end": b-start})
        result.append({**item, "ruby_annotations": annotations, "ruby_warnings": warnings})
    return result


def ruby_tts_input(item: dict[str, Any], settings: dict[str, Any]) -> tuple[str, list[tuple[int, int]]]:
    tts = item.get("tts") or {}
    override = tts.get("text_override")
    if override is not None:
        if not isinstance(override, str) or not override.strip():
            raise ValueError(f"Empty/invalid TTS override: segment={item.get('segment_no')}")
        return override, []
    text = str(item["text"])
    corrections = {(c["base"], c["reading_raw"]): c["reading"]
                   for c in [*settings.get("kana_size", []), *settings.get("corrections", [])]}
    gaiji = settings.get("gaiji", {})
    parts, protected = [], []
    cursor = size = 0
    for annotation in item.get("ruby_annotations", []):
        # Gaiji text applies even with ruby off; it is plain text, so book rules may still match it.
        if annotation["kind"] == "gaiji":
            if annotation["src"] not in gaiji:
                continue
            reading = gaiji[annotation["src"]]
        elif annotation["kind"] == "pronunciation" and settings.get("enabled"):
            reading = corrections.get((annotation["base"], annotation["reading_raw"]), annotation["reading_raw"])
        else:
            continue
        a, b = annotation["text_start"], annotation["text_end"]
        if not 0 <= cursor <= a <= b <= len(text) or text[a:b] != annotation["base"]:
            raise ValueError(f"Invalid ruby span: segment={item.get('segment_no')}")
        prefix = text[cursor:a]
        parts.extend((prefix, reading))
        size += len(prefix)
        if annotation["kind"] != "gaiji":
            protected.append((size, size + len(reading)))
        size += len(reading)
        cursor = b
    parts.append(text[cursor:])
    return "".join(parts), protected


def replace_unprotected(text: str, protected: list[tuple[int, int]], pattern: str,
                        replacement: str, *, regex: bool) -> tuple[str, list[tuple[int, int]]]:
    """Match against the whole sentence, preserving regex anchors and context."""
    if not regex and pattern not in text:
        return text, protected
    changes = []
    for match in re.finditer(pattern if regex else re.escape(pattern), text):
        a, b = match.span()
        if any(a < y and b > x or a == b and x < a < y for x, y in protected):
            continue
        changes.append((a, b, match.expand(replacement) if regex else replacement))
    for a, b, replacement_text in reversed(changes):
        delta = len(replacement_text) - (b - a)
        text = text[:a] + replacement_text + text[b:]
        protected = [(x + delta, y + delta) if x >= b else (x, y) for x, y in protected]
    return text, protected
