from __future__ import annotations

import html
import posixpath
import re
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from fastapi import HTTPException

from ..utils.files import read_json, write_json

OPS_NS = {"opf": "http://www.idpf.org/2007/opf"}
DC_NS = {"dc": "http://purl.org/dc/elements/1.1/"}


def _normalize_text(text: str) -> str:
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<script.*?>.*?</script>", " ", raw)
    raw = re.sub(r"(?is)<style.*?>.*?</style>", " ", raw)
    raw = re.sub(r"(?i)<br\\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</p>", "\n\n", raw)
    raw = re.sub(r"(?i)</div>", "\n", raw)
    raw = re.sub(r"(?i)</h[1-6]>", "\n\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return _normalize_text(raw)


def _load_opf_root(zip_file: zipfile.ZipFile) -> tuple[Path, ET.Element]:
    container_xml = zip_file.read("META-INF/container.xml")
    container_root = ET.fromstring(container_xml)
    rootfile = container_root.find(".//{*}rootfile")
    if rootfile is None:
        raise HTTPException(status_code=500, detail="EPUB container.xml missing rootfile")

    opf_path = rootfile.attrib["full-path"]
    opf_dir = Path(opf_path).parent
    opf_root = ET.fromstring(zip_file.read(opf_path))
    return opf_dir, opf_root


def _extract_package_metadata(zip_file: zipfile.ZipFile) -> dict[str, str | None]:
    _opf_dir, opf_root = _load_opf_root(zip_file)
    metadata_node = opf_root.find(".//{*}metadata")
    if metadata_node is None:
        return {"title": None, "author": None, "language": None, "published": None}

    def _find_text(xpath: str) -> str | None:
        node = metadata_node.find(xpath, DC_NS)
        if node is None or not node.text:
            return None
        return node.text.strip()

    return {
        "title": _find_text("dc:title"),
        "author": _find_text("dc:creator"),
        "language": _find_text("dc:language"),
        "published": _find_text("dc:date"),
    }


def find_epub_cover_member(zip_file: zipfile.ZipFile) -> str | None:
    opf_dir, opf_root = _load_opf_root(zip_file)
    manifest = {
        item.attrib.get("id"): item
        for item in opf_root.findall(".//opf:manifest/opf:item", OPS_NS)
        if item.attrib.get("id")
    }

    cover_href: str | None = None
    for meta in opf_root.findall(".//{*}metadata/{*}meta"):
        if meta.attrib.get("name") == "cover":
            cover_id = meta.attrib.get("content")
            item = manifest.get(cover_id or "")
            if item is not None:
                cover_href = item.attrib.get("href")
                break

    if cover_href is None:
        for item in manifest.values():
            props = item.attrib.get("properties", "")
            if "cover-image" in props:
                cover_href = item.attrib.get("href")
                break

    if cover_href is None:
        for item in manifest.values():
            media_type = item.attrib.get("media-type", "")
            href = item.attrib.get("href", "").lower()
            if media_type.startswith("image/") and "cover" in href:
                cover_href = item.attrib.get("href")
                break

    if not cover_href:
        return None
    member = posixpath.normpath((opf_dir / cover_href).as_posix())
    return member if member in zip_file.namelist() else None


def prepare_epub_source(epub_path: Path, cover_reference: Path) -> None:
    """Record which EPUB member is the cover; readers and packages share that original asset."""
    with zipfile.ZipFile(epub_path) as zip_file:
        write_json(cover_reference, {"path": find_epub_cover_member(zip_file)})


_unpack_lock = threading.Lock()


def ensure_epub_contents(paths: Any) -> Path:
    """The unpacked EPUB is a local cache of original.epub, rebuilt when the EPUB file changes."""
    epub_stat = paths.epub.stat()
    signature = [epub_stat.st_mtime_ns, epub_stat.st_size]
    marker = paths.workspace_dir / "epub_contents.json"
    with _unpack_lock:
        if read_json(marker, default=None) != signature or not paths.epub_contents_dir.is_dir():
            # A failed rebuild must not leave the previous completion marker valid.
            marker.unlink(missing_ok=True)
            shutil.rmtree(paths.epub_contents_dir, ignore_errors=True)
            with zipfile.ZipFile(paths.epub) as zip_file:
                _unpack_epub_contents(zip_file, paths.epub_contents_dir)
            write_json(marker, signature)
    return paths.epub_contents_dir


def _extract_chapter_title(raw: str, fallback: str) -> str:
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    if title_match:
        title_text = _html_to_text(title_match.group(1))
        if title_text:
            return title_text[:120]

    heading_match = re.search(r"(?is)<h[1-3][^>]*>(.*?)</h[1-3]>", raw)
    if heading_match:
        heading_text = _html_to_text(heading_match.group(1))
        if heading_text:
            return heading_text[:120]

    return fallback


def _unpack_epub_contents(zip_file: zipfile.ZipFile, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    root = output_dir.resolve()

    for member in zip_file.infolist():
        target = (root / member.filename).resolve()
        if target != root and root not in target.parents:
            continue

        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with zip_file.open(member) as source, target.open("wb") as destination:
            shutil.copyfileobj(source, destination)
