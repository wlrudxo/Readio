import gzip
from pathlib import Path
from unittest.mock import patch

import pytest

from app.services import project_service, reader_cache_service
from app.utils.files import ArtifactReadError, read_json, write_json
from app.utils.jsonl import read_jsonl, write_jsonl


@pytest.fixture(params=[("json", read_json, write_json), ("jsonl", read_jsonl, write_jsonl)])
def codec(request):
    return request.param


def test_gzip_roundtrip_preserves_unicode_uids_and_settings(tmp_path, codec):
    extension, read, write = codec
    value = [{"segment_uid": f"seg_{i:012x}", "text": "「本当？」\n안녕", "source": {"text_start": i},
              "tts": {"skip": False, "text_override": None}, "seed": 12345} for i in range(500)]
    plain, compressed = (tmp_path / f"data.{extension}", tmp_path / f"data.{extension}.gz")
    write(plain, value)
    write(compressed, value)
    assert read(compressed) == read(plain) == value
    assert compressed.stat().st_size < plain.stat().st_size / 4
    original = compressed.read_bytes()
    write(compressed, value)
    assert compressed.read_bytes() == original


@pytest.mark.parametrize("damage", ["header", "truncated", "checksum", "json"])
def test_corrupt_gzip_fails_closed_without_modifying_file(tmp_path, codec, damage):
    extension, read, write = codec
    path = tmp_path / f"data.{extension}.gz"
    write(path, [{"segment_uid": "seg_123456789abc"}])
    valid = path.read_bytes()
    damaged = {"header": b"not gzip", "truncated": valid[:-6],
               "checksum": valid[:-8] + bytes([valid[-8] ^ 1]) + valid[-7:],
               "json": gzip.compress(b'{"broken":\n')}[damage]
    path.write_bytes(damaged)
    with pytest.raises(ArtifactReadError, match="data"):
        read(path)
    assert path.read_bytes() == damaged


def test_failed_compressed_replace_preserves_original_and_removes_staging(tmp_path, codec):
    extension, read, write = codec
    path = tmp_path / f"data.{extension}.gz"
    write(path, [{"text": "original", "segment_uid": "seg_123456789abc"}])
    original = path.read_bytes()
    with patch.object(Path, "replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            write(path, [{"text": "changed"}])
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


def test_project_uses_only_compressed_artifact_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    paths = project_service.ensure_project_dirs("book")
    artifacts = (paths.document_model_json, paths.segments_jsonl, paths.viewer_document_cache_json)
    assert all(path.suffix == ".gz" for path in artifacts)
    for path in artifacts:
        path.with_suffix("").write_text("{}", encoding="utf-8")
    assert project_service.get_book_paths("book") == paths
    assert reader_cache_service.reader_document_cache_path("book", "viewer_document.json.gz") == paths.viewer_document_cache_json
