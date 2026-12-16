from __future__ import annotations

import copy
import hashlib
import posixpath
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from fastapi import HTTPException

from ..ui_error import UiError
from .epub_dom_utils import (
    TEXT_BLOCK_TAGS,
    contains_nested_text_block as _contains_nested_text_block,
    is_gaiji_image as _is_gaiji_image,
    iter_visible_text as _iter_visible_text,
    local_name as _local_name,
    looks_like_media_block as _looks_like_media_block,
    strip_element_namespaces as _strip_element_namespaces,
)
from .extract_service import ensure_epub_contents
from .project_service import BookPaths, get_book_paths, load_book
from ..utils.files import file_stat_signature, read_json, write_json
from .epub_chapter_service import build_chapters, CHAPTER_SCHEMA_VERSION, ILLUSTRATION_TITLE
from .ruby_annotation_service import extract_ruby_annotations, normalize_document_text, RUBY_SCHEMA_VERSION

OPF_NS = {"opf": "http://www.idpf.org/2007/opf"}
DC_NS = {"dc": "http://purl.org/dc/elements/1.1/"}

READER_EXCLUDED_ROLES = {"titlepage", "toc", "copyright", "colophon", "frontmatter", "backmatter", "bookwalker"}
SEGMENT_EXCLUDED_ROLES = READER_EXCLUDED_ROLES | {"cover", "visual_frontmatter", "illustration"}


def _is_image_only_blocks(blocks: list[dict[str, Any]]) -> bool:
    if not blocks:
        return False
    return all(str(block.get("content_kind") or "") == "image" for block in blocks)


def _element_html(node: ET.Element) -> str:
    cloned = copy.deepcopy(node)
    _strip_element_namespaces(cloned)
    return ET.tostring(cloned, encoding="unicode", method="html")


def _extract_anchor_ids(node: ET.Element) -> list[str]:
    anchors: list[str] = []
    seen: set[str] = set()
    for descendant in node.iter():
        for attr_name in ("id", "name"):
            value = str(descendant.get(attr_name) or "").strip()
            if value and value not in seen:
                seen.add(value)
                anchors.append(value)
    return anchors


def _extract_asset_refs(node: ET.Element) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    for descendant in node.iter():
        for attr_name in ("src", "srcset", "href", "data", "poster"):
            value = str(descendant.get(attr_name) or "").strip()
            if value and not value.startswith("#") and value not in seen:
                seen.add(value)
                refs.append(value)
    return refs


def _resolve_href(base_dir: Path, raw_href: str) -> tuple[str, str]:
    href = str(raw_href or "").strip()
    href_path, _, anchor = href.partition("#")
    if not href_path:
        return "", anchor
    joined = posixpath.normpath(posixpath.join(base_dir.as_posix(), href_path))
    return joined, anchor


def _load_container_rootfile(epub_contents_dir: Path) -> str:
    container_path = epub_contents_dir / "META-INF" / "container.xml"
    if not container_path.exists():
        raise HTTPException(status_code=500, detail="EPUB container.xml missing")
    root = ET.fromstring(container_path.read_text(encoding="utf-8"))
    rootfile = root.find(".//{*}rootfile")
    if rootfile is None:
        raise HTTPException(status_code=500, detail="EPUB container.xml missing rootfile")
    opf_path = str(rootfile.attrib.get("full-path") or "").strip()
    if not opf_path:
        raise HTTPException(status_code=500, detail="EPUB rootfile missing full-path")
    return opf_path


def _metadata_text(metadata_node: ET.Element | None, xpath: str) -> str | None:
    if metadata_node is None:
        return None
    node = metadata_node.find(xpath, DC_NS)
    if node is None or not node.text:
        return None
    return node.text.strip()


def _build_metadata(opf_root: ET.Element) -> dict[str, str | None]:
    metadata_node = opf_root.find(".//{*}metadata")
    modified = None
    if metadata_node is not None:
        for meta in metadata_node.findall(".//{*}meta"):
            if meta.attrib.get("property") == "dcterms:modified" and meta.text:
                modified = meta.text.strip()
                break
    return {
        "title": _metadata_text(metadata_node, "dc:title"),
        "author": _metadata_text(metadata_node, "dc:creator"),
        "language": _metadata_text(metadata_node, "dc:language"),
        "published": _metadata_text(metadata_node, "dc:date"),
        "modified": modified,
    }


def _build_manifest(opf_root: ET.Element, opf_dir: Path, epub_contents_dir: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    resources: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for item in opf_root.findall(".//opf:manifest/opf:item", OPF_NS):
        item_id = str(item.attrib.get("id") or "").strip()
        href = str(item.attrib.get("href") or "").strip()
        if not item_id or not href:
            continue
        path, _anchor = _resolve_href(opf_dir, href)
        resource = {
            "id": item_id,
            "path": path,
            "href": href,
            "media_type": item.attrib.get("media-type"),
            "properties": str(item.attrib.get("properties") or "").split(),
            "exists": (epub_contents_dir / path).exists(),
        }
        resources.append(resource)
        by_id[item_id] = resource
    return resources, by_id


def _parse_nav_toc(opf_root: ET.Element, opf_dir: Path, epub_contents_dir: Path, resources_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    nav_resource = next(
        (
            resource
            for resource in resources_by_id.values()
            if "nav" in resource.get("properties", [])
        ),
        None,
    )
    if not nav_resource:
        return []
    nav_path = str(nav_resource["path"])
    nav_file = epub_contents_dir / nav_path
    if not nav_file.exists():
        return []

    root = ET.fromstring(nav_file.read_text(encoding="utf-8"))
    toc_nav = None
    for nav in root.findall(".//{*}nav"):
        nav_type = nav.attrib.get("{http://www.idpf.org/2007/ops}type") or nav.attrib.get("type")
        if nav_type == "toc":
            toc_nav = nav
            break
    if toc_nav is None:
        return []

    nav_dir = Path(nav_path).parent
    entries: list[dict[str, Any]] = []
    for link in toc_nav.findall(".//{*}a"):
        href = str(link.attrib.get("href") or "").strip()
        title = normalize_document_text("".join(link.itertext()))
        if not href or not title:
            continue
        path, anchor = _resolve_href(nav_dir, href)
        entries.append(
            {
                "toc_index": len(entries) + 1,
                "title": title,
                "href": f"{path}#{anchor}" if anchor else path,
                "path": path,
                "anchor": anchor,
                "target": {
                    "path": path,
                    "anchor": anchor,
                },
            }
        )
    return entries


def _is_epub2_package(opf_root: ET.Element) -> bool:
    version = str(opf_root.attrib.get("version") or "").strip()
    return version.startswith("2")


def _parse_ncx_toc(opf_root: ET.Element, opf_dir: Path, epub_contents_dir: Path, resources_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    spine_node = opf_root.find(".//opf:spine", OPF_NS)
    toc_id = str(spine_node.attrib.get("toc") or "").strip() if spine_node is not None else ""
    ncx_resource = resources_by_id.get(toc_id) if toc_id else None
    if not ncx_resource:
        ncx_resource = next(
            (
                resource
                for resource in resources_by_id.values()
                if str(resource.get("media_type") or "") == "application/x-dtbncx+xml"
            ),
            None,
        )
    if not ncx_resource:
        return []
    ncx_path = str(ncx_resource.get("path") or "")
    ncx_file = epub_contents_dir / ncx_path
    if not ncx_file.exists():
        return []

    root = ET.fromstring(ncx_file.read_text(encoding="utf-8"))
    nav_dir = Path(ncx_path).parent
    entries: list[dict[str, Any]] = []

    def visit(nav_point: ET.Element, depth: int) -> None:
        label = nav_point.find(".//{*}navLabel/{*}text")
        content = nav_point.find("{*}content")
        title = normalize_document_text("".join(label.itertext())) if label is not None else None
        href = str(content.attrib.get("src") or "").strip() if content is not None else ""
        if href and title:
            path, anchor = _resolve_href(nav_dir, href)
            entries.append(
                {
                    "toc_index": len(entries) + 1,
                    "title": title,
                    "href": f"{path}#{anchor}" if anchor else path,
                    "path": path,
                    "anchor": anchor,
                    "depth": depth,
                    "target": {
                        "path": path,
                        "anchor": anchor,
                    },
                }
            )
        for child in nav_point.findall("{*}navPoint"):
            visit(child, depth + 1)

    nav_map = root.find(".//{*}navMap")
    if nav_map is not None:
        for nav_point in nav_map.findall("{*}navPoint"):
            visit(nav_point, 1)
    return entries


def _project_relative_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


_BACKMATTER_TEXT_SIGNALS = (
    "著者紹介", "著者プロフィール", "初出", "表紙イラスト", "表紙デザイン", "電子書籍版発行", "底本",
    "発行者", "発行所", "ご注意", "無断で複製", "無断で、複製", "著作権法", "知的財産権",
    "この作品はフィクションです", "この物語はフィクションです", "本作はフィクション",
    "実在の人物・団体・事件とは一切関係がありません", "実在の個人・団体等とは無関係です",
    "装丁：", "本文図版：", "この電子書籍は",
)
_BACKMATTER_TEXT_SIGNALS_EN = (
    "abouttheauthor", "what’snextonyourreadinglist", "whatsnextonyourreadinglist",
    "discovernextgreatread", "discoveryournextgreatread", "signupnow",
)
_SINGLE_SIGNAL_MAX_CHARS = 600


def _classify_role(
    path: str,
    title: str,
    blocks: list[dict[str, Any]],
    toc_paths: set[str],
    first_body_path: str | None,
    is_before_first_body: bool,
) -> str:
    normalized_path = path.lower()
    normalized_title = re.sub(r"\s+", "", title.lower())
    normalized_body_text = re.sub(
        r"\s+",
        "",
        "\n".join(str(block.get("text") or "") for block in blocks if block.get("content_kind") == "text"),
    )
    normalized_body_text_lower = normalized_body_text.lower()
    if (
        path in toc_paths
        or "toc" in normalized_path
        or "navigation" in normalized_path
        or normalized_title in {"目次", "contents", "tableofcontents"}
        or normalized_title.startswith("contents,")
    ):
        return "toc"
    if "cover" in normalized_path or normalized_title in {"表紙", "cover"}:
        return "cover"
    if "titlepage" in normalized_path or normalized_title.startswith("titlepage,") or normalized_title == "titlepage":
        return "titlepage"
    if "bookwalker" in normalized_path:
        return "bookwalker"
    if "colophon" in normalized_path or "okuzuke" in normalized_path or normalized_title in {"奥付", "colophon"}:
        return "colophon"
    if "copyright" in normalized_path or normalized_title.startswith("copyright,") or normalized_title == "copyright":
        return "copyright"
    if "caution" in normalized_path:
        return "frontmatter"
    if len(normalized_body_text) < 500 and len(blocks) <= 4 and normalized_body_text.startswith(("装画", "装丁", "表紙イラスト", "本文図版", "カバー装画", "カバー・口絵")):
        return "frontmatter"
    if len(normalized_body_text) < 1000 and any(signal in normalized_body_text for signal in (
        "本電子書籍は縦書き", "一部の漢字が簡略体", "縦書き表示での閲覧を推奨",
    )):
        return "frontmatter"
    if first_body_path and path != first_body_path and is_before_first_body and _is_image_only_blocks(blocks):
        return "visual_frontmatter"
    if first_body_path and path != first_body_path and is_before_first_body and len(blocks) <= 4:
        if normalized_body_text.startswith(("装画", "装丁", "表紙イラスト", "本文図版")):
            return "frontmatter"
        normalized_title_key = re.sub(r"[\W_]+", "", normalized_title)
        normalized_body_title_key = re.sub(r"[\W_]+", "", normalized_body_text_lower)
        if normalized_title_key and normalized_body_title_key == normalized_title_key:
            return "titlepage"
    # Do not discard a textual spine item solely because it appears before the
    # first chapter listed in the TOC. Publishers commonly omit prologues,
    # epigraphs, and other narrative lead-ins from the TOC even though those
    # items are linear reading content. Explicit front/back-matter signals above
    # and below remain authoritative; otherwise preserve the text as body.
    if len(blocks) <= 4 and normalized_body_text.startswith("小学館ｅＢｏｏｋｓ"):
        return "titlepage"
    if (
        "abouttheauthor" in normalized_title
        or "othertitles" in normalized_title
        or "discovernextgreatread" in normalized_title
        or "discoveryournextgreatread" in normalized_title
        or "著者紹介" in normalized_title
        or "著者プロフィール" in normalized_title
    ):
        return "backmatter"
    signals = [signal for signal in _BACKMATTER_TEXT_SIGNALS if signal in normalized_body_text]
    signals += [signal for signal in _BACKMATTER_TEXT_SIGNALS_EN if signal in normalized_body_text_lower]
    author_profile = (
        len(blocks) <= 3
        and "生まれ" in normalized_body_text
        and ("受賞" in normalized_body_text or "デビュー" in normalized_body_text)
    )
    # Colophons and notices repeat several of these phrases or are short. A single phrase in a
    # longer page is incidental: 【初出情報】 under a bonus story, 「ご注意を」 in dialogue, 「底本」
    # in an afterword. Treating those as back matter dropped whole stories from narration.
    if len(normalized_body_text) < 2500 and (
        author_profile
        or len(signals) >= 2
        or (signals and len(normalized_body_text) < _SINGLE_SIGNAL_MAX_CHARS)
    ):
        return "backmatter"
    return "body"


def _extract_title(root: ET.Element, fallback: str) -> str:
    title_node = root.find(".//{*}title")
    if title_node is not None:
        title = normalize_document_text("".join(title_node.itertext()))
        if title:
            return title
    return fallback


def _find_body(root: ET.Element) -> ET.Element:
    for node in root.iter():
        if _local_name(str(node.tag)) == "body":
            return node
    raise HTTPException(status_code=500, detail="EPUB XHTML missing body")


def _extract_blocks(raw: str, *, starting_content_no: int) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
    root = ET.fromstring(raw)
    body = _find_body(root)
    blocks: list[dict[str, Any]] = []
    content_no = starting_content_no
    block_index = 0
    node_blocks: dict[ET.Element, int] = {}

    for node in body.iter():
        tag = _local_name(str(node.tag))
        if tag in TEXT_BLOCK_TAGS:
            if _contains_nested_text_block(node):
                continue
            text = normalize_document_text("".join(_iter_visible_text(node)))
            if not text:
                continue
            block_index += 1
            node_blocks.update((descendant, block_index) for descendant in node.iter())
            content_no += 1
            text_kind = "heading" if tag in {"h1", "h2", "h3", "h4", "h5", "h6"} else "body"
            blocks.append(
                {
                    "content_no": content_no,
                    "block_index": block_index,
                    "content_kind": "text",
                    "text_kind": text_kind,
                    "heading_level": int(tag[1]) if text_kind == "heading" else None,
                    "text": text,
                    "html": _element_html(node),
                    **extract_ruby_annotations(node, text),
                    "anchor_ids": _extract_anchor_ids(node),
                    "asset_refs": _extract_asset_refs(node),
                }
            )
            continue
        if _looks_like_media_block(node):
            block_index += 1
            node_blocks.update((descendant, block_index) for descendant in node.iter())
            content_no += 1
            blocks.append(
                {
                    "content_no": content_no,
                    "block_index": block_index,
                    "content_kind": "image",
                    "text_kind": None,
                    "text": "",
                    "html": _element_html(node),
                    "anchor_ids": _extract_anchor_ids(node),
                    "asset_refs": _extract_asset_refs(node),
                }
            )

    anchor_blocks = {}
    next_index = None
    for node in reversed(list(body.iter())):
        next_index = node_blocks.get(node, next_index)
        if next_index is not None:
            for key in ("id", "name"):
                if node.get(key):
                    anchor_blocks[node.attrib[key]] = next_index
    return blocks, content_no, anchor_blocks


def _first_body_toc_path(toc_entries: list[dict[str, Any]]) -> str | None:
    for entry in toc_entries:
        title = re.sub(r"\s+", "", str(entry.get("title") or "").lower())
        path = str(entry.get("path") or "")
        if title in {"表紙", "cover", "目次", "contents", "奥付", "colophon"}:
            continue
        if path:
            return path
    return None


def _toc_title_role(title: Any) -> str:
    normalized = re.sub(r"\s+", "", str(title or "").lower())
    if normalized in {"表紙", "cover", "目次", "contents", "tableofcontents"}:
        return "frontmatter"
    if (
        "著者紹介" in normalized
        or "著者プロフィール" in normalized
        or "abouttheauthor" in normalized
        or "奥付" in normalized
        or "colophon" in normalized
    ):
        return "backmatter"
    return "body"


def _build_visual_frontmatter_chapter(spine_items: list[dict[str, Any]], reader_spine_paths: list[str]) -> dict[str, Any] | None:
    visual_paths: list[str] = []
    for item in spine_items:
        if not item.get("include_in_reader") or not item.get("path"):
            continue
        if item.get("include_in_segments"):
            break
        role = str(item.get("role") or "")
        if role not in {"cover", "visual_frontmatter"}:
            continue
        path = str(item.get("path") or "")
        if path in reader_spine_paths:
            visual_paths.append(path)
    if not visual_paths:
        return None
    first_path = visual_paths[0]
    return {
        "index": 0,
        "title": "Cover",
        "href": first_path,
        "path": first_path,
        "anchor": "",
        "source": "visual_frontmatter",
        "block_index": 0,
    }


def epub_sha256(paths: BookPaths) -> str:
    # Only the digest travels with the model. Each PC caches it against local file stats.
    signature = list(file_stat_signature(paths.epub))
    cache = paths.runtime_cache_dir / "epub_identity.json"
    identity = read_json(cache, default={})
    if identity.get("signature") == signature:
        return identity["sha256"]
    with paths.epub.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    write_json(cache, {"signature": signature, "sha256": digest})
    return digest


def epub_matches_document(paths: BookPaths, model: dict[str, Any]) -> bool:
    if "source" not in model:
        return True
    if not paths.epub.is_file():
        return False
    digest = epub_sha256(paths)
    expected = model["source"].get("epub_sha256")
    if expected:
        return digest == expected

    # Pre-stamp books have no portable digest. Verify their original text once
    # on this PC, without rewriting the synced model or rebuilding segments.
    cache = paths.runtime_cache_dir / "legacy_epub.json"
    signature = list(file_stat_signature(paths.document_model_json))
    previous = read_json(cache, default={})
    if previous.get("model") == signature:
        return previous["sha256"] == digest
    with zipfile.ZipFile(paths.epub) as epub:
        members = set(epub.namelist())
        for item in model["spine"]:
            if not item["include_in_segments"] or not item["blocks"]:
                continue
            path = item["path"]
            if path not in members:
                return False
            blocks, _, _ = _extract_blocks(epub.read(path).decode("utf-8"), starting_content_no=0)
            if [b["text"] for b in blocks] != [b["text"] for b in item["blocks"]]:
                return False
    write_json(cache, {"model": signature, "sha256": digest})
    return True


def build_document_model(book_id: str, *, save: bool = True, previous_chapter_uids: dict[str, str] | None = None) -> dict[str, Any]:
    load_book(book_id)
    paths = get_book_paths(book_id)
    epub_path = paths.epub
    epub_contents_dir = paths.epub_contents_dir
    if not epub_path.exists():
        raise UiError(404, f"EPUB not found: {epub_path}", "errors.epubMissing", epub_path)
    digest = epub_sha256(paths)
    ensure_epub_contents(paths)

    opf_path = _load_container_rootfile(epub_contents_dir)
    opf_file = epub_contents_dir / opf_path
    if not opf_file.exists():
        raise HTTPException(status_code=500, detail=f"EPUB OPF not found: {opf_path}")
    opf_dir = Path(opf_path).parent
    opf_root = ET.fromstring(opf_file.read_text(encoding="utf-8"))
    resources, resources_by_id = _build_manifest(opf_root, opf_dir, epub_contents_dir)
    metadata = _build_metadata(opf_root)
    if _is_epub2_package(opf_root):
        toc_entries = _parse_ncx_toc(opf_root, opf_dir, epub_contents_dir, resources_by_id)
    else:
        toc_entries = _parse_nav_toc(opf_root, opf_dir, epub_contents_dir, resources_by_id)
        if not toc_entries:
            toc_entries = _parse_ncx_toc(opf_root, opf_dir, epub_contents_dir, resources_by_id)
    toc_paths = {
        str(entry.get("path"))
        for entry in toc_entries
        if re.sub(r"\s+", "", str(entry.get("title") or "").lower()) in {"目次", "contents", "tableofcontents"}
    }
    toc_paths.update(
        _resolve_href(opf_dir, ref.attrib["href"])[0]
        for ref in opf_root.findall(".//opf:guide/opf:reference", OPF_NS)
        if ref.get("type") == "toc"
    )
    first_body_path = _first_body_toc_path(toc_entries)
    spine_itemrefs = opf_root.findall(".//opf:spine/opf:itemref", OPF_NS)
    first_body_spine_index = next(
        (
            index
            for index, entry in enumerate(spine_itemrefs)
            if resources_by_id.get(str(entry.attrib.get("idref") or "").strip(), {}).get("path") == first_body_path
        ),
        None,
    )
    toc_title_by_path = {entry["path"]: entry["title"] for entry in reversed(toc_entries)}

    spine_items: list[dict[str, Any]] = []
    content_no = 0
    for spine_index, itemref in enumerate(spine_itemrefs):
        idref = str(itemref.attrib.get("idref") or "").strip()
        resource = resources_by_id.get(idref)
        if not resource:
            raise HTTPException(status_code=500, detail=f"Spine item missing manifest resource: {idref}")
        path = str(resource["path"])
        source_path = epub_contents_dir / path
        title = Path(path).stem
        blocks: list[dict[str, Any]] = []
        anchor_blocks = {}
        if source_path.exists() and str(resource.get("media_type") or "").startswith("application/xhtml"):
            raw = source_path.read_text(encoding="utf-8")
            parsed_root = ET.fromstring(raw)
            title = _extract_title(parsed_root, title)
            blocks, content_no, anchor_blocks = _extract_blocks(raw, starting_content_no=content_no)
            body = _find_body(parsed_root)
            has_toc_nav = any(
                _local_name(node.tag) == "nav" and (node.get("id") == "toc" or "toc" in node.get("{http://www.idpf.org/2007/ops}type", "").split())
                for node in body.iter()
            )
            first_text = next((b["text"] for b in blocks if b["content_kind"] == "text"), "")
            if has_toc_nav or (re.fullmatch(r"(?:上巻|下巻)?目次", re.sub(r"\s+", "", first_text)) and len(body.findall(".//{*}a")) >= 2):
                toc_paths.add(path)
        display_title = toc_title_by_path.get(path) or title

        role = _classify_role(
            path,
            title,
            blocks,
            toc_paths,
            first_body_path,
            first_body_spine_index is not None and spine_index < first_body_spine_index,
        )
        if path in toc_title_by_path and _toc_title_role(toc_title_by_path[path]) == "backmatter":
            role = "backmatter"
        text_blocks = [b for b in blocks if b["content_kind"] == "text"]
        if role == "body" and ILLUSTRATION_TITLE.search(display_title) and sum(len(b["text"]) for b in text_blocks) < 200 and any(b["content_kind"] == "image" for b in blocks):
            role = "illustration"
        if role == "body" and path not in toc_title_by_path and len(text_blocks) <= 4:
            def title_key(value: str) -> str:
                value = re.sub(r"[（(].*?[)）]|新装版|上下合本版", "", value)
                return re.sub(r"[\W_]+", "", value)
            author = title_key(metadata.get("author") or "")
            page_title = title_key("".join(b["text"] for b in text_blocks))
            if author and page_title.endswith(author):
                page_title = page_title[:-len(author)]
            if page_title and page_title == title_key(metadata.get("title") or ""):
                role = "titlepage"
        include_in_reader = role not in READER_EXCLUDED_ROLES
        include_in_segments = role not in SEGMENT_EXCLUDED_ROLES
        spine_items.append(
            {
                "spine_index": spine_index,
                "idref": idref,
                "path": path,
                "linear": itemref.attrib.get("linear", "yes") != "no",
                "properties": str(itemref.attrib.get("properties") or "").split(),
                "role": role,
                "include_in_reader": include_in_reader,
                "include_in_segments": include_in_segments,
                "title": display_title,
                "blocks": blocks if include_in_reader else [],
                "anchor_blocks": anchor_blocks,
                "excluded_block_count": 0 if include_in_reader else len(blocks),
            }
        )

    chapters, chapter_diagnostics = build_chapters(
        spine_items, toc_entries, previous_chapter_uids or {},
    )
    visual_frontmatter = _build_visual_frontmatter_chapter(spine_items, [s["path"] for s in spine_items if s["include_in_reader"]])
    if visual_frontmatter is not None:
        chapters.insert(0, visual_frontmatter)
    for index, chapter in enumerate(chapters):
        chapter["reader_chapter_index"] = index
    model = {
        "schema_version": 2,
        "chapter_schema_version": CHAPTER_SCHEMA_VERSION,
        "ruby_schema_version": RUBY_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "epub_sha256": digest,
            "epub_path": _project_relative_posix(epub_path, paths.project_dir),
            "opf_path": opf_path,
        },
        "metadata": metadata,
        "resources": resources,
        "spine": spine_items,
        "toc": toc_entries,
        "reader_chapters": chapters,
        "chapter_diagnostics": chapter_diagnostics,
        "exclusions": [
            {
                "path": item["path"],
                "role": item["role"],
                "reason": item["role"],
                "excluded_block_count": item.get("excluded_block_count", 0),
            }
            for item in spine_items
            if not item.get("include_in_reader")
        ],
    }
    if save:
        write_json(paths.document_model_json, model)
    return model
