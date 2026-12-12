from __future__ import annotations

import json
import urllib.error
import zipfile

import pytest
from fastapi import HTTPException

from app.services import metadata_provider_service as metadata, project_service
from app.utils.files import read_json, write_json


ISBN = "9784815603779"
BOOK_ID = "metadata-recovery"


@pytest.fixture
def book_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    paths = project_service.ensure_project_dirs(BOOK_ID)
    write_json(paths.book_json, {
        "id": BOOK_ID,
        "title": "Saved title",
        "favorite": True,
        "metadata": {
            "title": "Saved title", "isbn": ISBN, "publisher": "Saved publisher",
            "description": "Saved description", "series": "Saved series", "custom_note": "Keep me",
        },
    })
    with zipfile.ZipFile(paths.epub, "w") as epub:
        epub.writestr("META-INF/container.xml", '''
            <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
              <rootfiles><rootfile full-path="content.opf"/></rootfiles>
            </container>''')
        epub.writestr("content.opf", f'''
            <package xmlns="http://www.idpf.org/2007/opf" version="3.0">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:title>試験の本</dc:title><dc:language>ja</dc:language>
                <dc:identifier>{ISBN}</dc:identifier>
              </metadata>
            </package>''')
    write_json(paths.viewer_document_cache_json, {"fixture": "saved cache"})
    return paths


def catalog_response(url):
    assert url.startswith("https://api.openbd.jp/")
    return json.dumps([{
        "summary": {"isbn": ISBN, "title": "試験の本", "publisher": "New publisher"},
        "onix": {"CollateralDetail": {"TextContent": [{"Text": "New description"}]}},
    }]).encode("utf-8")


@pytest.mark.parametrize("failure", [
    urllib.error.HTTPError("https://catalog.invalid/", 503, "Unavailable", {}, None),
    urllib.error.URLError("offline"),
    TimeoutError("catalog timed out"),
], ids=["http-503", "offline", "timeout"])
def test_isbn_catalog_outage_preserves_book_and_cache_then_retry_succeeds(book_paths, monkeypatch, failure):
    before = book_paths.book_json.read_bytes()
    cache_before = book_paths.viewer_document_cache_json.read_bytes()
    epub_before = book_paths.epub.read_bytes()
    calls = []

    def unavailable(url):
        calls.append(url)
        raise failure

    monkeypatch.setattr(metadata, "_http_get", unavailable)
    with pytest.raises(HTTPException) as raised:
        metadata.regenerate_book_metadata(BOOK_ID)
    assert raised.value.status_code == 503
    assert "Metadata lookup failed" in raised.value.detail
    assert calls
    assert book_paths.book_json.read_bytes() == before
    assert book_paths.viewer_document_cache_json.read_bytes() == cache_before
    assert book_paths.epub.read_bytes() == epub_before

    monkeypatch.setattr(metadata, "_http_get", catalog_response)
    metadata.regenerate_book_metadata(BOOK_ID)
    # Read persisted data afresh, rather than relying on the update response.
    saved = read_json(book_paths.book_json)
    assert saved["favorite"] is True
    assert saved["metadata"]["custom_note"] == "Keep me"
    assert saved["metadata"]["publisher"] == "New publisher"
    assert saved["metadata"]["description"] == "New description"
    assert saved["metadata"]["metadata_source"]["provider"] == "openbd"
    assert "series" not in saved["metadata"]
    assert not book_paths.viewer_document_cache_json.exists()
    assert book_paths.epub.read_bytes() == epub_before


def test_isbn_not_in_catalogs_still_applies_opf_metadata(book_paths, monkeypatch):
    def not_found(url):
        if url.startswith("https://api.openbd.jp/"):
            return b"[null]"
        assert url.startswith("https://openlibrary.org/isbn/")
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(metadata, "_http_get", not_found)
    result = metadata.regenerate_book_metadata(BOOK_ID)
    assert result["lookup"]["errors"] == []
    assert result["lookup"]["provider"] == "opf"
    assert read_json(book_paths.book_json)["metadata"]["isbn"] == ISBN


def test_successful_fallback_catalog_is_used_after_first_provider_fails(book_paths, monkeypatch):
    def fallback(url):
        if url.startswith("https://api.openbd.jp/"):
            raise urllib.error.URLError("openbd unavailable")
        assert url.startswith("https://openlibrary.org/isbn/")
        return json.dumps({"title": "試験の本", "publishers": ["Fallback publisher"]}).encode("utf-8")

    monkeypatch.setattr(metadata, "_http_get", fallback)
    result = metadata.regenerate_book_metadata(BOOK_ID)
    assert result["lookup"]["errors"]
    assert read_json(book_paths.book_json)["metadata"]["publisher"] == "Fallback publisher"
    assert result["lookup"]["provider"] == "openlibrary"


def test_offline_refresh_does_not_query_catalogs(book_paths, monkeypatch):
    def unexpected_request(url):
        pytest.fail(f"Offline refresh requested {url}")

    monkeypatch.setattr(metadata, "_http_get", unexpected_request)
    result = metadata.regenerate_book_metadata(BOOK_ID, lookup=False)
    assert result["lookup"]["provider"] == "opf"
    assert read_json(book_paths.book_json)["metadata"]["isbn"] == ISBN
