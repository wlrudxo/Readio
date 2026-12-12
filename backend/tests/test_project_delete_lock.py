import pytest
from fastapi import HTTPException

from app.services import project_service
from app.services.project_state_service import acquire_project_operation


def test_delete_rejects_active_mutation_and_preserves_project_and_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "workspace")
    project_service.create_book(book_id="delete-lock", title="Test")
    paths = project_service.get_book_paths("delete-lock")
    audio = paths.audio_segments_dir / "original.wav"
    audio.write_bytes(b"original audio")
    with acquire_project_operation("delete-lock", "tts_publish"):
        with pytest.raises(HTTPException) as caught:
            project_service.delete_book("delete-lock")
        assert caught.value.status_code == 409
        assert paths.book_json.is_file()
        assert audio.read_bytes() == b"original audio"
    assert project_service.delete_book("delete-lock")["deleted"] is True
    assert not paths.project_dir.exists()
    assert not paths.workspace_dir.exists()
