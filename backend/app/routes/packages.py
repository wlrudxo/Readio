import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ..ui_error import UiError
from ..services import audiobook_package_service as packages
from ..services import listening_library_service as library
from ..services.library_read_service import get_audio_path, get_playback
from ..config import LOCAL_RUNTIME_ROOT

router = APIRouter(tags=["audiobook-packages"])


class ImportPackageRequest(BaseModel):
    path: str


class ExportPackageRequest(BaseModel):
    chapter_uids: list[str]
    output_dir: str | None = None
    base_package_path: str | None = None


class PreviewPackageRequest(BaseModel):
    chapter_uids: list[str] | None = None
    base_package_path: str | None = None


class PublishLibraryRequest(BaseModel):
    book_ids: list[str] | None = None
    dry_run: bool = False


@router.post("/readio-library/publish/stream")
def publish_readio_library(payload: PublishLibraryRequest) -> StreamingResponse:
    from ..services.readio_library_service import publish_library

    def stream():
        for event in publish_library(payload.book_ids, dry_run=payload.dry_run):
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@router.post("/packages/import")
def import_package(payload: ImportPackageRequest) -> dict:
    path = Path(payload.path)
    if not path.is_file():
        raise UiError(404, f"Package file not found: {path}", "errors.packageMissing", path)
    return packages.import_package(path)


@router.post("/books/{book_id}/package/export")
def export_package(book_id: str, payload: ExportPackageRequest) -> dict:
    if library.is_package_entry(book_id):
        raise UiError(403, "Packages do not provide production functions", "errors.readOnly")
    output_dir = Path(payload.output_dir) if payload.output_dir else LOCAL_RUNTIME_ROOT / "exports"
    base = Path(payload.base_package_path) if payload.base_package_path else None
    return packages.export_package(book_id, payload.chapter_uids, output_dir, base)


@router.post("/books/{book_id}/package/preview")
def preview_package(book_id: str, payload: PreviewPackageRequest) -> dict:
    if library.is_package_entry(book_id):
        raise UiError(403, "Packages do not provide production functions", "errors.readOnly")
    base = Path(payload.base_package_path) if payload.base_package_path else None
    return packages.preview_export(book_id, payload.chapter_uids, base)


@router.get("/books/{book_id}/playback")
def playback_manifest(book_id: str) -> dict:
    return get_playback(book_id)


@router.get("/books/{book_id}/audio")
def audio_file(book_id: str, media_uid: str, version: int | None = None) -> FileResponse:
    return FileResponse(get_audio_path(book_id, media_uid, version))
