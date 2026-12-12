from pathlib import Path

import pytest
from fastapi import HTTPException

from app.routes.books import BookNotesRequest, get_book_notes, put_book_notes
from app.services import project_service
from app.utils import files


def test_notes_are_project_only_and_failed_save_keeps_the_previous_text(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path)
    text = "# 등장인물\n\n- **민**과 친구들\n"
    request = BookNotesRequest(text=text)
    for entry, status in [("missing", 404), ("package:book", 403)]:
        with pytest.raises(HTTPException) as error:
            put_book_notes(entry, request)
        assert error.value.status_code == status
    assert not list(tmp_path.iterdir())

    root = tmp_path / "book"
    files.write_json(root / "book.json", {"id": "book", "title": "Test"})
    assert get_book_notes("book") == {"text": ""}
    assert not (root / "notes.md").exists()
    put_book_notes("book", request)
    assert (root / "notes.md").read_text(encoding="utf-8") == text

    def locked(source: Path, target: Path):
        raise PermissionError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(files, "replace_with_retry", locked)
        with pytest.raises(PermissionError):
            put_book_notes("book", BookNotesRequest(text="new"))
    assert get_book_notes("book") == {"text": text}
    assert not list(root.glob("*.tmp"))
    put_book_notes("book", BookNotesRequest(text=""))
    assert get_book_notes("book") == {"text": ""}
