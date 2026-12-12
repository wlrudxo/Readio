import mimetypes
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from ..services import book_notes_service
from ..services import library_folder_service
from ..services import project_service
from ..services import library_read_service as library_read
from ..services import listening_library_service as listening_library
from ..services.library_progress_service import studio_progress_batch
from ..services.cover_service import get_cover_thumbnail_path
from ..services.document_v2_bootstrap_service import (
    bootstrap_document_v2,
    get_document_v2_status,
    preview_document_v2_rebuild,
    stream_bootstrap_document_v2,
)
from ..services.extract_service import (
    _extract_package_metadata,
)
from ..services.metadata_provider_service import (
    choose_metadata_title,
    infer_metadata_from_filename,
    regenerate_all_book_metadata,
    regenerate_book_metadata,
    schedule_metadata_lookup,
)
from ..services.project_maintenance_service import (
    cleanup_all_orphan_generated_media,
    reset_all_generated_artifacts,
    reset_generated_project_artifacts,
    scan_all_orphan_generated_media,
    stream_rebuild_all_segments,
    stream_update_outdated_document_v2_projects,
)

import zipfile

router = APIRouter(prefix="/books", tags=["books"])

VIEWER_HTML_EXTENSIONS = {".html", ".xhtml", ".htm"}


class CreateBookRequest(BaseModel):
    id: str
    title: str
    source_epub: str | None = None
    character_cast_json: str | None = None
    speaker_labels_tsv: str | None = None


class ImportEpubRequest(BaseModel):
    source_epub: str
    id: str | None = None
    title: str | None = None


class FavoriteBookRequest(BaseModel):
    favorite: bool


class BookNotesRequest(BaseModel):
    text: str


@router.post("/catalog/{section}")
def catalog_batch(section: Literal["project", "package"], book_ids: list[str]) -> dict:
    load = project_service.list_books if section == "project" else listening_library.list_package_books
    return {"items": load(book_ids)}


@router.get("")
def list_books(section: Literal["project", "package"] | None = None) -> dict:
    if section is None:
        return {"items": project_service.list_books() + listening_library.list_package_books()}
    ids = project_service.project_ids() if section == "project" else listening_library.package_ids()
    return {**catalog_batch(section, ids[:40]), "remaining": ids[40:]}


@router.post("/studio-progress")
def get_studio_progress(book_ids: list[str]) -> dict:
    return studio_progress_batch(book_ids)


@router.get("/{book_id}")
def get_book(book_id: str) -> dict:
    return library_read.get_book(book_id)


@router.get("/{book_id}/notes")
def get_book_notes(book_id: str) -> dict:
    return {"text": book_notes_service.read_notes(book_id)}


@router.put("/{book_id}/notes")
def put_book_notes(book_id: str, payload: BookNotesRequest) -> dict:
    book_notes_service.save_notes(book_id, payload.text)
    return {"text": payload.text}


@router.get("/{book_id}/project-location")
def get_book_project_location(book_id: str) -> dict:
    book = project_service.load_book(book_id)
    paths = project_service.get_book_paths(book["id"])
    return {
        "book_id": book["id"],
        "project_dir": str(paths.project_dir.resolve()),
        "source_dir": str(paths.source_dir.resolve()),
        "source_epub": str(paths.epub.resolve()),
    }


@router.delete("/{book_id}")
def delete_book(book_id: str) -> dict:
    if listening_library.is_package_entry(book_id):
        result = listening_library.remove_package(book_id)
    else:
        result = project_service.delete_book(book_id)
    library_folder_service.forget_book(book_id)
    return result


@router.post("")
def create_book(payload: CreateBookRequest) -> dict:
    workspace = project_service.LOCAL_PROJECT_WORKSPACE_ROOT / project_service.normalize_book_id(payload.id)
    new_workspace = not workspace.exists()
    created = project_service.create_book(
        book_id=payload.id,
        title=payload.title,
        source_epub=payload.source_epub,
        character_cast_json=payload.character_cast_json,
        speaker_labels_tsv=payload.speaker_labels_tsv,
    )
    if payload.source_epub:
        return _prepare_imported_book(created["id"], new_workspace=new_workspace)
    return created


def _prepare_imported_book(book_id: str, *, new_workspace: bool) -> dict:
    """Build the document for a newly created project.

    EPUB metadata is applied now; the catalog lookup (NDL/openBD, often 10 s+) runs in the background.
    """
    try:
        document_v2 = bootstrap_document_v2(book_id)
        metadata = regenerate_book_metadata(book_id, lookup=False)
    except Exception:
        project_service.cleanup_failed_import(project_service.get_book_paths(book_id), new_workspace=new_workspace)
        raise
    schedule_metadata_lookup(book_id)
    return {
        "status": "ok",
        "book": metadata["book"],
        "document_v2": document_v2,
        "metadata_lookup": metadata["lookup"],
    }


@router.post("/import-epub")
def import_epub(payload: ImportEpubRequest) -> dict:
    epub_path = Path(payload.source_epub)
    if not epub_path.exists():
        return {"status": "error", "detail": f"EPUB not found: {epub_path}"}

    with zipfile.ZipFile(epub_path) as zf:
        detected_title = _extract_package_metadata(zf).get("title")

    filename_metadata = infer_metadata_from_filename(epub_path)
    filename_title = filename_metadata.get("title")
    title = payload.title or choose_metadata_title(detected_title, filename_title) or epub_path.stem
    book_id = payload.id or title
    return create_book(CreateBookRequest(id=book_id, title=title, source_epub=str(epub_path)))


@router.post("/maintenance/reset-generated")
def reset_generated_artifacts() -> dict:
    return reset_all_generated_artifacts()


@router.post("/{book_id}/maintenance/reset-generated")
def reset_book_generated_artifacts(book_id: str) -> dict:
    return reset_generated_project_artifacts(book_id)


@router.post("/maintenance/rebuild-segments/stream")
def rebuild_generated_segments_stream() -> StreamingResponse:
    return StreamingResponse(stream_rebuild_all_segments(), media_type="application/x-ndjson")


@router.post("/maintenance/update-document-v2/stream")
def update_document_v2_projects_stream() -> StreamingResponse:
    return StreamingResponse(stream_update_outdated_document_v2_projects(), media_type="application/x-ndjson")


@router.get("/maintenance/orphan-generated-media")
def scan_orphan_generated_media() -> dict:
    return scan_all_orphan_generated_media()


@router.post("/maintenance/orphan-generated-media/cleanup")
def cleanup_orphan_generated_media() -> dict:
    return cleanup_all_orphan_generated_media()


@router.post("/metadata/regenerate")
def regenerate_all_metadata() -> dict:
    return regenerate_all_book_metadata()


@router.post("/{book_id}/metadata/regenerate")
def regenerate_book_metadata_route(book_id: str) -> dict:
    return regenerate_book_metadata(book_id)


@router.post("/{book_id}/favorite")
def update_book_favorite(book_id: str, payload: FavoriteBookRequest) -> dict:
    """Returns the updated book record for both kinds, so the library can read `favorite` directly."""
    if listening_library.is_package_entry(book_id):
        listening_library.put_record(listening_library.package_book_id(book_id), "settings", "favorite", {"favorite": payload.favorite})
        return library_read.get_book(book_id)
    return project_service.update_book_favorite(book_id, payload.favorite)


_COVER_CACHE_HEADERS = {"Cache-Control": "private, max-age=3600"}


@router.get("/{book_id}/cover")
def get_book_cover(book_id: str):
    return FileResponse(library_read.get_cover_path(book_id), headers={"Cache-Control": "private, no-cache"})


@router.get("/{book_id}/cover-thumbnail")
def get_book_cover_thumbnail(book_id: str, version: int | None = None):
    return FileResponse(
        get_cover_thumbnail_path(book_id, version),
        media_type="image/jpeg",
        headers=_COVER_CACHE_HEADERS,
    )


@router.get("/{book_id}/viewer/document")
def get_book_viewer_document(book_id: str) -> dict:
    return library_read.get_reader(book_id)


@router.get("/{book_id}/document-v2/status")
def get_book_document_v2_status(book_id: str) -> dict:
    return get_document_v2_status(book_id)


@router.get("/{book_id}/document-v2/rebuild-preview")
def preview_book_document_v2_rebuild(book_id: str) -> dict:
    return preview_document_v2_rebuild(book_id)


@router.post("/{book_id}/document-v2/bootstrap/stream")
def bootstrap_book_document_v2_stream(book_id: str) -> StreamingResponse:
    return StreamingResponse(stream_bootstrap_document_v2(book_id), media_type="application/x-ndjson")


@router.get("/{book_id}/viewer/file/{asset_path:path}")
def get_book_viewer_file(book_id: str, asset_path: str):
    requested = library_read.get_asset_path(book_id, asset_path)

    if requested.suffix.lower() in VIEWER_HTML_EXTENSIONS:
        raise HTTPException(
            status_code=410,
            detail=f"Direct EPUB HTML viewer is retired. Use /books/{book_id}/viewer/document.",
        )

    media_type, _ = mimetypes.guess_type(str(requested))
    if media_type:
        return FileResponse(requested, media_type=media_type)

    return FileResponse(requested)
