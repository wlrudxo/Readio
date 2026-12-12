from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.routes import books
from app.services import project_service, library_progress_service as progress, listening_library_service as listening
from app.utils.files import ArtifactReadError, write_json
from app.utils.jsonl import write_jsonl
from app.services.timeline_storage_service import write_timeline_file


def _segment(segment_uid: str, *, skip: bool = False) -> dict:
    return {
        "segment_uid": segment_uid,
        "segment_no": 1,
        "text": segment_uid,
        "text_kind": "scene_break" if skip else "body",
    }


class ProjectLibraryVoiceStatsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        db_patch = patch.object(listening, "DATABASE_PATH", Path(self.temp_dir.name) / "state.sqlite3")
        db_patch.start()
        self.addCleanup(db_patch.stop)
        self.projects_dir = Path(self.temp_dir.name) / "projects"
        self.projects_patch = patch.object(project_service, "PROJECTS_DIR", self.projects_dir)
        self.projects_patch.start()
        self.addCleanup(self.projects_patch.stop)
        self.local_cache_patch = patch.object(
            project_service,
            "LOCAL_PROJECT_WORKSPACE_ROOT",
            Path(self.temp_dir.name) / "local-projects",
        )
        self.local_cache_patch.start()
        self.addCleanup(self.local_cache_patch.stop)
        self.paths = project_service.ensure_project_dirs("book")
        write_json(
            self.paths.book_json,
            {
                "id": "book",
                "title": "Book",
                "library": {
                    "voice_generated_count": 99,
                    "voice_total_count": 99,
                    "voice_generation_percent": 100,
                },
            },
        )
        write_jsonl(
            self.paths.segments_jsonl,
            [
                _segment("current-1"),
                _segment("current-2"),
                _segment("skipped", skip=True),
            ],
        )

    def test_batch_derives_voice_stats_from_current_segments_and_timeline(self) -> None:
        write_timeline_file(
            self.paths.timeline_json,
            {
                "items": [
                    {"segment_uid": "current-1", "duration_ms": 200},
                    {"segment_uid": "obsolete-uid"},
                ]
            },
        )
        book_json_before = self.paths.book_json.read_bytes()
        book_json_mtime_before = self.paths.book_json.stat().st_mtime_ns

        with patch.object(progress, "read_jsonl", side_effect=AssertionError("scanned before display")):
            book = books.list_books("project")["items"][0]
        self.assertNotIn("studio_progress", book)
        self.assertNotIn("voice_generated_count", book["library"])
        first = books.get_studio_progress([book["id"]])["book"]
        self.assertEqual(first["studio_progress"]["generated_count"], 1)

        self.assertEqual(
            first["library"],
            {
                "voice_generated_count": 1,
                "voice_total_count": 2,
                "voice_generation_percent": 50.0,
            },
        )

        write_timeline_file(
            self.paths.timeline_json,
            {"items": [{"segment_uid": "current-1", "duration_ms": 200}, {"segment_uid": "current-2", "duration_ms": 200}]},
        )
        second = books.get_studio_progress(["book"])["book"]

        self.assertEqual(second["library"]["voice_generated_count"], 2)
        self.assertEqual(second["library"]["voice_generation_percent"], 100.0)
        self.assertEqual(self.paths.book_json.read_bytes(), book_json_before)
        self.assertEqual(self.paths.book_json.stat().st_mtime_ns, book_json_mtime_before)

    def test_missing_timeline_is_an_empty_generated_state(self) -> None:
        self.paths.timeline_json.unlink(missing_ok=True)

        book = books.get_studio_progress(["book"])["book"]

        self.assertEqual(book["library"]["voice_generated_count"], 0)
        self.assertEqual(book["library"]["voice_total_count"], 2)
        self.assertEqual(book["library"]["voice_generation_percent"], 0.0)

    def test_unchanged_voice_stats_artifacts_reuse_cached_result(self) -> None:
        write_timeline_file(
            self.paths.timeline_json,
            {"items": [{"segment_uid": "current-1", "duration_ms": 200}]},
        )

        with patch.object(
            progress,
            "read_jsonl",
            wraps=progress.read_jsonl,
        ) as read_segments:
            first = books.get_studio_progress(["book"])["book"]
            second = books.get_studio_progress(["book"])["book"]

        self.assertEqual(first["library"], second["library"])
        self.assertEqual(read_segments.call_count, 1)

    def test_malformed_existing_timeline_fails_closed(self) -> None:
        self.paths.timeline_json.write_text("{not-json", encoding="utf-8")

        result = books.get_studio_progress(["book"])["book"]
        self.assertIn(str(self.paths.timeline_json), result["progress_error"])
        self.assertNotIn("studio_progress", result)
        with self.assertRaises(ArtifactReadError):
            progress.get_studio_progress("book")

    def test_shelf_ignores_retired_voice_cache_and_repairs_only_the_progress_cache(self):
        retired = self.paths.runtime_cache_dir / "voice_stats.json"
        sidecar = self.paths.runtime_cache_dir / progress.SIDECAR_NAME
        for path in (sidecar, retired):
            path.write_text("{bad", encoding="utf-8")
        with self.assertLogs(progress.logger, level="WARNING"):
            result = books.get_studio_progress(["book"])["book"]
        self.assertEqual(result["studio_progress"]["segment_count"], 2)
        self.assertNotEqual(sidecar.read_text(encoding="utf-8"), "{bad")
        self.assertEqual(retired.read_text(encoding="utf-8"), "{bad")

    def test_document_model_character_count_is_exposed_as_metadata(self) -> None:
        document_model = {
            "schema_version": 2,
            "toc": [{"title": "Chapter 1"}],
            "spine": [
                {
                    "blocks": [
                        {"content_kind": "text", "text": "Hello world"},
                        {"content_kind": "image", "text": "ignored"},
                        {"content_kind": "text", "text": "\n日 本 語\t"},
                    ]
                }
            ],
        }
        stats = project_service.build_library_stats_from_document_model(document_model)
        book = project_service.build_book_record_candidate(
            "book",
            "Book",
            paths=self.paths,
            existing={},
            library_stats=stats,
            voice_stats={},
            document_model_ready=True,
            segments_ready=False,
            reader_document_ready=False,
            speaker_labels_ready=False,
            timeline_ready=False,
            has_epub=True,
            character_cast_ready=False,
        )

        self.assertEqual(stats["character_count"], 13)
        self.assertEqual(book["metadata"]["character_count"], 13)
        self.assertEqual(book["library"]["character_count"], 13)


if __name__ == "__main__":
    unittest.main()
