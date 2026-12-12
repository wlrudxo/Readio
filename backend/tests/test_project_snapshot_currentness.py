from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app.services import (
    document_v2_bootstrap_service,
    project_service,
    project_snapshot_service,
)
from app.services.segment_identity_service import build_segment_uid
from app.services.segmentation_ruleset_service import DEFAULT_SEGMENTATION_SETTINGS, build_segment_manifest
from app.utils.files import read_json, write_json
from app.utils.jsonl import write_jsonl


class ProjectSnapshotCurrentnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.projects_patch = patch.object(
            project_service,
            "PROJECTS_DIR",
            Path(self.temp_dir.name) / "projects",
        )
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
        self.model = {
            "schema_version": 2,
            "spine": [
                {
                    "path": "chapter.xhtml",
                    "include_in_reader": True,
                    "include_in_segments": True,
                    "blocks": [
                        {
                            "block_index": 1,
                            "content_kind": "text",
                            "text_kind": "body",
                            "text": "Hello.",
                        }
                    ],
                }
            ],
            "toc": [],
            "reader_chapters": [
                {"chapter_uid": "chapter_0000", "index": 1, "title": "Chapter", "href": "chapter.xhtml"}
            ],
        }
        segment = {
            "chapter_uid": "chapter_0000",
            "segment_no": 1,
            "text": "Hello.",
            "text_kind": "sentence",
            "source": {
                "path": "chapter.xhtml",
                "block_index": 1,
                "sentence_index": 1,
                "text_start": 0,
                "text_end": 6,
            },
        }
        self.segments = [{**segment, "segment_uid": build_segment_uid(segment)}]
        self.overrides = {"schema_version": 1, "splits": []}
        self._write_current_snapshot()

    def _write_current_snapshot(self) -> None:
        write_json(
            self.paths.book_json,
            {"id": "book", "title": "Book", "project_revision": 1},
        )
        write_json(
            self.paths.project_state_json,
            {
                "schema_version": 1,
                "project_revision": 1,
                "updated_at": "now",
                "last_operation": "document_v2_rebuild",
            },
        )
        write_json(self.paths.document_model_json, self.model)
        write_jsonl(self.paths.segments_jsonl, self.segments)
        write_json(self.paths.segment_overrides_json, self.overrides)
        write_json(
            self.paths.segment_manifest_json,
            build_segment_manifest(
                segments=self.segments,
                document_model=self.model,
                segment_overrides=self.overrides,
                segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
            ),
        )

    def _require_stale(self) -> HTTPException:
        with self.assertRaises(HTTPException) as raised:
            project_snapshot_service.require_current_project_snapshot("book")
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(
            raised.exception.detail["code"],
            "document_v2_rebuild_required",
        )
        self.assertEqual(raised.exception.detail["book_id"], "book")
        return raised.exception

    def test_current_snapshot_returns_segments(self) -> None:
        snapshot = project_snapshot_service.require_current_project_snapshot("book")

        self.assertEqual([item["segment_uid"] for item in snapshot["segments"]], [self.segments[0]["segment_uid"]])
        self.assertEqual(snapshot["segments"][0]["chapter_title"], "Chapter")
        self.assertEqual(snapshot["status"]["problems"], [])
        self.assertEqual(snapshot["status"]["segmentation"]["status"], "current")

    def test_changed_inputs_require_rebuild(self) -> None:
        cases = {
            "document_model": lambda: write_json(
                self.paths.document_model_json,
                {**self.model, "spine": [{**self.model["spine"][0], "blocks": [
                    {**self.model["spine"][0]["blocks"][0], "text": "Changed."}]}]},
            ),
            "segment_overrides": lambda: write_json(self.paths.segment_overrides_json, {
                "schema_version": 1,
                "splits": [{"source": {"path": "chapter.xhtml", "block_index": 1, "text_start": 0, "text_end": 6},
                            "parts": ["Hel", "lo."]}],
            }),
            "version": lambda: write_json(self.paths.segment_manifest_json, {
                **read_json(self.paths.segment_manifest_json),
                "segmentation_ruleset": {"version": "segmentation-rules-older", "settings": DEFAULT_SEGMENTATION_SETTINGS},
            }),
        }
        for problem, change in cases.items():
            with self.subTest(problem=problem):
                self._write_current_snapshot()
                change()
                self.assertEqual(self._require_stale().detail["problems"], [problem])

    def test_missing_manifest_or_segments_require_rebuild(self) -> None:
        self.paths.segment_manifest_json.unlink()
        self.assertEqual(self._require_stale().detail["problems"], ["segment_manifest_missing"])
        self._write_current_snapshot()
        self.paths.segments_jsonl.unlink()
        self.assertEqual(self._require_stale().detail["problems"], ["segments_missing"])

    def test_incomplete_transaction_requires_rebuild(self) -> None:
        (project_snapshot_service.document_v2_transaction_root(self.paths) / "pending").mkdir(parents=True)

        self.assertIn("incomplete_rebuild_transaction", self._require_stale().detail["problems"])

    def test_status_check_is_read_only(self) -> None:
        write_json(self.paths.segment_manifest_json, {
            **read_json(self.paths.segment_manifest_json),
            "segmentation_ruleset": {"version": "segmentation-rules-older", "settings": DEFAULT_SEGMENTATION_SETTINGS},
        })
        before = {path: path.read_bytes() for path in self.paths.project_dir.rglob("*") if path.is_file()}

        status = document_v2_bootstrap_service.get_document_v2_status("book")

        self.assertFalse(status["snapshot_current"])
        self.assertEqual(status["segmentation"]["stored"]["version"], "segmentation-rules-older")
        self.assertEqual(before, {path: path.read_bytes() for path in self.paths.project_dir.rglob("*") if path.is_file()})


if __name__ == "__main__":
    unittest.main()
