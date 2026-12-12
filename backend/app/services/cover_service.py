from __future__ import annotations

import io
import uuid
import zipfile
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageOps

from ..utils.files import replace_with_retry, write_text_atomic
from . import listening_library_service as library, project_service
from .extract_service import ensure_epub_contents


THUMBNAIL_SIZE = (360, 540)
THUMBNAIL_QUALITY = 82


def find_cover_path(book_id: str) -> Path:
    paths = project_service.get_book_paths(book_id)
    if paths.cover_image is not None:
        ensure_epub_contents(paths)
    if paths.cover_image is not None and paths.cover_image.is_file():
        return paths.cover_image
    raise HTTPException(status_code=404, detail=f"Cover not found for book: {book_id}")


def _save_thumbnail(source: Path | io.BytesIO, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "L"}:
                image = image.convert("RGB")
            image.save(temporary, format="JPEG", quality=THUMBNAIL_QUALITY, optimize=True)
        replace_with_retry(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def get_cover_thumbnail_path(book_id: str, version: int | None = None) -> Path:
    if library.is_package_entry(book_id):
        manifest, root = library.resolve_package(book_id, version)
        if not manifest["cover_file"]:
            raise HTTPException(status_code=404, detail="Package cover is missing")
        # Outside the immutable version directory, which is compared on reimport.
        target = root.parents[1] / "cache" / f"cover-{manifest['package_version']}.jpg"
        return target if target.is_file() else _save_thumbnail(root / manifest["cover_file"], target)

    paths = project_service.get_book_paths(book_id)
    if not paths.cover_member or not paths.epub.is_file():
        raise HTTPException(status_code=404, detail=f"Cover not found for book: {book_id}")
    target = paths.cover_thumbnail
    marker = target.with_suffix(".version")
    signature = f"{paths.cover_version}:{paths.cover_member}"
    if target.is_file() and marker.is_file() and marker.read_text(encoding="utf-8") == signature:
        return target
    with zipfile.ZipFile(paths.epub) as epub:
        try:
            source = epub.read(paths.cover_member)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Cover not found for book: {book_id}") from exc
    _save_thumbnail(io.BytesIO(source), target)
    write_text_atomic(marker, signature)
    return target
