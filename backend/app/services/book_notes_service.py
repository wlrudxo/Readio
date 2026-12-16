from pathlib import Path

from ..ui_error import UiError
from ..utils.files import read_artifact_text, write_text_atomic
from . import listening_library_service as library
from . import project_service
from .project_state_service import acquire_project_operation

NOTES_FILE = "notes.md"


def _project_notes_path(book_id: str) -> Path:
    paths = project_service.get_book_paths(book_id)
    if not paths.book_json.is_file():
        raise UiError(404, f"Book not found: {book_id}", "errors.bookMissing", book_id)
    return paths.project_dir / NOTES_FILE


def read_notes(entry_id: str) -> str:
    if library.is_package_entry(entry_id):
        manifest, root = library.resolve_package(entry_id)
        if "notes_file" not in manifest:
            return ""
        return read_artifact_text(root / manifest["notes_file"]).removeprefix("\ufeff")
    path = _project_notes_path(entry_id)
    try:
        return read_artifact_text(path).removeprefix("\ufeff")
    except FileNotFoundError:
        return ""


def save_notes(book_id: str, text: str) -> None:
    with acquire_project_operation(book_id, "book_notes_update", blocking=True):
        write_text_atomic(_project_notes_path(book_id), text)
