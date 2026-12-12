import shutil
import zipfile
from types import SimpleNamespace

import pytest

from app.services import extract_service as extract


@pytest.fixture
def source(tmp_path):
    paths = SimpleNamespace(epub=tmp_path / "원본.epub", workspace_dir=tmp_path,
                            epub_contents_dir=tmp_path / "epub_contents")
    with zipfile.ZipFile(paths.epub, "w") as archive:
        archive.writestr("OPS/본문.xhtml", "<p>日本語와 한글</p>")
    extract.ensure_epub_contents(paths)
    return paths


def test_missing_cache_is_rebuilt_even_when_marker_matches(source):
    shutil.rmtree(source.epub_contents_dir)
    restored = extract.ensure_epub_contents(source)
    assert (restored / "OPS/본문.xhtml").read_text(encoding="utf-8") == "<p>日本語와 한글</p>"


def test_failed_rebuild_does_not_mark_partial_cache_complete(source, monkeypatch):
    shutil.rmtree(source.epub_contents_dir)
    unpack = extract._unpack_epub_contents

    def interrupted(archive, target):
        target.mkdir()
        (target / "partial.txt").write_text("incomplete")
        raise OSError("interrupted extraction")

    monkeypatch.setattr(extract, "_unpack_epub_contents", interrupted)
    with pytest.raises(OSError, match="interrupted extraction"):
        extract.ensure_epub_contents(source)
    monkeypatch.setattr(extract, "_unpack_epub_contents", unpack)
    restored = extract.ensure_epub_contents(source)
    assert (restored / "OPS/본문.xhtml").is_file()
    assert not (restored / "partial.txt").exists()
