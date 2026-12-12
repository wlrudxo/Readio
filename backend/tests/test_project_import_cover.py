from __future__ import annotations

import io
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image

from app.routes import books
from app.services import project_service
from app.services.cover_service import find_cover_path, get_cover_thumbnail_path


class ProjectImportCoverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.projects_patch = patch.object(project_service, "PROJECTS_DIR", self.root / "projects")
        self.projects_patch.start()
        self.addCleanup(self.projects_patch.stop)
        self.local_cache_patch = patch.object(
            project_service,
            "LOCAL_PROJECT_WORKSPACE_ROOT",
            self.root / "local-projects",
        )
        self.local_cache_patch.start()
        self.addCleanup(self.local_cache_patch.stop)

    def test_partial_project_recording_and_pending_publish_block_reimport(self) -> None:
        paths = project_service.ensure_project_dirs("old")
        source = self.root / "new.epub"
        source.write_bytes(b"new")
        for existing in (paths.epub, paths.speaker_labels_tsv, paths.audio_segments_dir / "old_voice.wav",
                         paths.workspace_dir / "tts_publish_transactions" / "pending" / "journal.json"):
            with self.subTest(existing=existing):
                existing.parent.mkdir(parents=True, exist_ok=True)
                existing.write_bytes(b"original")
                with self.assertRaises(HTTPException) as conflict:
                    project_service.create_book(book_id="OLD", title="Other", source_epub=str(source))
                self.assertEqual(conflict.exception.status_code, 409)
                self.assertEqual(existing.read_bytes(), b"original")
                self.assertFalse(paths.book_json.exists())
                existing.unlink()

    def test_cache_only_id_survives_failed_copy_and_can_be_reused(self) -> None:
        paths = project_service.ensure_project_dirs("reuse")
        cache = paths.runtime_cache_dir / "other.json"
        cache.write_bytes(b"before")
        source = self.root / "broken.epub"
        source.write_bytes(b"invalid zip")
        with self.assertRaises(zipfile.BadZipFile):
            project_service.create_book(book_id="reuse", title="Book", source_epub=str(source))
        self.assertFalse(paths.epub.exists())
        self.assertEqual(cache.read_bytes(), b"before")
        project_service.create_book(book_id="reuse", title="Book")
        with self.assertRaises(HTTPException) as duplicate:
            project_service.create_book(book_id="reuse", title="Other")
        self.assertEqual(duplicate.exception.status_code, 409)

    def test_create_book_extracts_cover_before_returning_library_record(self) -> None:
        epub_path = self.root / "source.epub"
        image_buffer = io.BytesIO()
        Image.new("RGB", (8, 12), color=(30, 60, 90)).save(image_buffer, format="PNG")
        with zipfile.ZipFile(epub_path, "w") as epub:
            epub.writestr(
                "META-INF/container.xml",
                """<?xml version="1.0"?>
                <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
                  <rootfiles><rootfile full-path="OPS/content.opf"/></rootfiles>
                </container>""",
            )
            epub.writestr(
                "OPS/content.opf",
                """<?xml version="1.0"?>
                <package xmlns="http://www.idpf.org/2007/opf" version="3.0">
                  <metadata><meta name="cover" content="cover-image"/></metadata>
                  <manifest>
                    <item id="cover-image" href="images/cover.png" media-type="image/png"/>
                    <item id="p" href="body.xhtml" media-type="application/xhtml+xml"/>
                  </manifest>
                  <spine><itemref idref="p"/></spine>
                </package>""",
            )
            epub.writestr("OPS/images/cover.png", image_buffer.getvalue())
            epub.writestr("OPS/body.xhtml", "<html><body><p>本文です。</p></body></html>")

        created = project_service.create_book(
            book_id="new-book",
            title="New Book",
            source_epub=str(epub_path),
        )

        self.assertEqual(created["metadata"]["cover_image"], "OPS/images/cover.png")
        self.assertTrue(get_cover_thumbnail_path("new-book").is_file())
        paths = project_service.get_book_paths("new-book")
        self.assertFalse(paths.epub_contents_dir.exists())
        self.assertEqual(find_cover_path("new-book").read_bytes(), image_buffer.getvalue())
        self.assertTrue(paths.cover_image.is_relative_to(self.root / "local-projects"))
        self.assertTrue(paths.cover_thumbnail.is_relative_to(self.root / "local-projects"))
        self.assertFalse((paths.source_dir / "epub_contents").exists())
        self.assertFalse((paths.project_dir / "cache").exists())
        self.assertFalse((paths.project_dir / "audio").exists())

        books.bootstrap_document_v2("new-book")
        replacement = io.BytesIO()
        Image.new("RGB", (800, 1200), color="red").save(replacement, format="PNG")
        with zipfile.ZipFile(epub_path) as old, zipfile.ZipFile(paths.epub, "w") as new:
            for member in old.namelist():
                if member == "OPS/images/cover.png":
                    new.writestr("OPS/images/front.png", replacement.getvalue())
                else:
                    new.writestr(member, old.read(member).replace(b"cover.png", b"front.png"))
        books.bootstrap_document_v2("new-book")
        updated = project_service.load_book("new-book")
        self.assertEqual(updated["metadata"]["cover_image"], "OPS/images/front.png")
        self.assertNotEqual(updated["cover_version"], created["cover_version"])
        with Image.open(get_cover_thumbnail_path("new-book")) as thumb:
            self.assertEqual(thumb.size, (360, 540))
            self.assertGreater(thumb.getpixel((0, 0))[0], 250)

    def test_import_without_body_text_fails_clearly_and_leaves_no_project(self) -> None:
        epub_path = self.root / "images-only.epub"
        with zipfile.ZipFile(epub_path, "w") as epub:
            epub.writestr(
                "META-INF/container.xml",
                """<?xml version="1.0"?>
                <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
                  <rootfiles><rootfile full-path="OPS/content.opf"/></rootfiles>
                </container>""",
            )
            epub.writestr(
                "OPS/content.opf",
                """<?xml version="1.0"?>
                <package xmlns="http://www.idpf.org/2007/opf" version="3.0">
                  <metadata><dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">Images Only</dc:title></metadata>
                  <manifest><item id="p1" href="p1.xhtml" media-type="application/xhtml+xml"/></manifest>
                  <spine><itemref idref="p1"/></spine>
                </package>""",
            )
            epub.writestr(
                "OPS/p1.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="page1.jpg"/></body></html>',
            )

        with self.assertRaises(HTTPException) as raised:
            books.import_epub(books.ImportEpubRequest(source_epub=str(epub_path)))

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("본문 텍스트가 없습니다", raised.exception.detail)
        paths = project_service.get_book_paths("Images Only")
        self.assertFalse(paths.project_dir.exists())
        self.assertFalse(paths.workspace_dir.exists())


if __name__ == "__main__":
    unittest.main()
