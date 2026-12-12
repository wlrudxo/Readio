from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app.services import project_maintenance_service, project_service
from app.services.segment_identity_service import build_segment_uid
from app.services.segmentation_ruleset_service import (
    DEFAULT_SEGMENTATION_SETTINGS,
    build_segment_manifest,
    segment_override_signature,
)
from app.utils.files import ArtifactReadError, read_json, write_json
from app.utils.jsonl import write_jsonl
from app.services.timeline_storage_service import write_timeline_file


class ProjectMaintenanceSafetyTests(unittest.TestCase):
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
        self.segment = {**segment, "segment_uid": build_segment_uid(segment)}
        self.overrides = {"schema_version": 1, "splits": []}
        self._write_current_snapshot()

    @property
    def audio_path(self) -> Path:
        return self.paths.audio_segments_dir / f"{self.segment['segment_uid']}_narrator.wav"

    def _write_current_snapshot(self, *, overrides: dict | None = None) -> None:
        active_overrides = overrides or self.overrides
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
        write_jsonl(self.paths.segments_jsonl, [self.segment])
        write_json(self.paths.segment_overrides_json, active_overrides)
        write_json(
            self.paths.segment_manifest_json,
            build_segment_manifest(
                segments=[self.segment],
                document_model=self.model,
                segment_overrides=active_overrides,
                segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
            ),
        )

    def _write_labels(self, segment_no: int = 1) -> None:
        self.paths.speaker_labels_tsv.write_text(
            f"segment_no\tspeaker\n{segment_no}\tnarrator\n",
            encoding="utf-8",
        )

    def _write_valid_timeline(self, *, segment_uid: str | None = None) -> None:
        write_timeline_file(
            self.paths.timeline_json,
            {
                "items": [
                    {
                        "segment_uid": segment_uid or self.segment["segment_uid"],
                        "speaker_key_snapshot": "narrator",
                    }
                ],
                "unresolved_items": [{"reason": "keep-diagnostics"}],
            },
        )

    def test_changed_label_keeps_published_voice_only(self) -> None:
        self._write_valid_timeline()
        self.audio_path.write_bytes(b"published")
        self.paths.speaker_labels_tsv.write_text("segment_no\tspeaker\n1\tnew_voice\n", encoding="utf-8")
        unpublished = self.audio_path.with_name(f"{self.segment['segment_uid']}_new_voice.wav")
        unpublished.touch()
        before = self.paths.timeline_json.read_bytes()

        result = project_maintenance_service.cleanup_project_orphan_generated_media("book")

        self.assertEqual(result["deleted_count"], 1)
        self.assertFalse(unpublished.exists())
        self.assertEqual(self.audio_path.read_bytes(), b"published")
        self.assertEqual(self.paths.timeline_json.read_bytes(), before)

    def test_missing_or_stale_segments_never_delete_audio(self) -> None:
        self._write_labels()
        self.audio_path.write_bytes(b"valuable audio")

        self.paths.segments_jsonl.unlink()
        with self.assertRaises(HTTPException) as missing:
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(missing.exception.detail["code"], "document_v2_rebuild_required")
        self.assertEqual(self.audio_path.read_bytes(), b"valuable audio")

        self._write_current_snapshot()
        manifest = read_json(self.paths.segment_manifest_json)
        write_json(self.paths.segment_manifest_json, {**manifest, "segmentation_ruleset": {"version": "older"}})
        with self.assertRaises(HTTPException) as stale:
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(stale.exception.detail["code"], "document_v2_rebuild_required")
        self.assertEqual(self.audio_path.read_bytes(), b"valuable audio")

    def test_missing_malformed_or_incomplete_labels_never_delete_media(self) -> None:
        self.audio_path.write_bytes(b"valuable audio")
        self._write_valid_timeline()
        timeline_before = self.paths.timeline_json.read_bytes()

        with self.assertRaises(HTTPException) as missing:
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(missing.exception.detail["code"], "orphan_cleanup_labels_required")
        self.assertEqual(self.audio_path.read_bytes(), b"valuable audio")
        self.assertEqual(self.paths.timeline_json.read_bytes(), timeline_before)

        self.paths.speaker_labels_tsv.write_text(
            "segment_no\tspeaker\nnot-a-valid-row\n",
            encoding="utf-8",
        )
        with self.assertRaises(ArtifactReadError):
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(self.audio_path.read_bytes(), b"valuable audio")
        self.assertEqual(self.paths.timeline_json.read_bytes(), timeline_before)

        self._write_labels(segment_no=999)
        with self.assertRaises(HTTPException) as incomplete:
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(
            incomplete.exception.detail["code"],
            "orphan_cleanup_labels_incomplete",
        )
        self.assertEqual(self.audio_path.read_bytes(), b"valuable audio")
        self.assertEqual(self.paths.timeline_json.read_bytes(), timeline_before)

    def test_empty_labels_are_allowed_only_without_generated_dependents(self) -> None:
        write_timeline_file(self.paths.timeline_json, {"items": [], "unresolved_items": []})

        result = project_maintenance_service.cleanup_project_orphan_generated_media("book")

        self.assertEqual(result["orphan_count"], 0)
        self.assertEqual(result["deleted_count"], 0)

    def test_corrupt_timeline_or_export_manifest_aborts_before_deletion(self) -> None:
        self._write_labels()
        orphan_audio = self.paths.audio_segments_dir / "seg_deadbeef0000_narrator.wav"
        orphan_audio.write_bytes(b"orphan but recoverable")
        self.paths.timeline_json.write_text("{bad json", encoding="utf-8")

        with self.assertRaises(ArtifactReadError):
            project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertEqual(orphan_audio.read_bytes(), b"orphan but recoverable")

        write_timeline_file(self.paths.timeline_json, {"items": []})
        export_path = self.paths.project_dir / "audio" / "exports" / "segments_1_1.mp3"
        export_path.parent.mkdir(parents=True, exist_ok=True)  # Legacy export fixture
        export_path.write_bytes(b"valuable export")
        export_manifest = export_path.with_name(f"{export_path.name}.json")
        export_manifest.write_text("[]\n", encoding="utf-8")
        export_manifest_before = export_manifest.read_bytes()

        project_maintenance_service.cleanup_project_orphan_generated_media("book")
        self.assertFalse(orphan_audio.exists())
        self.assertEqual(export_path.read_bytes(), b"valuable export")
        self.assertEqual(export_manifest.read_bytes(), export_manifest_before)

    def test_timeline_write_failure_happens_before_media_unlink(self) -> None:
        self._write_labels()
        orphan_audio = self.paths.audio_segments_dir / "seg_deadbeef0000_narrator.wav"
        orphan_audio.write_bytes(b"orphan audio")
        self._write_valid_timeline(segment_uid="seg_deadbeef0000")
        timeline_before = self.paths.timeline_json.read_bytes()
        export_path = self.paths.project_dir / "audio" / "exports" / "orphan.mp3"
        export_path.parent.mkdir(parents=True, exist_ok=True)  # Legacy export fixture
        export_path.write_bytes(b"orphan export")

        with patch.object(
            project_maintenance_service,
            "write_timeline_file",
            side_effect=OSError("timeline write failed"),
        ):
            with self.assertRaisesRegex(OSError, "timeline write failed"):
                project_maintenance_service.cleanup_project_orphan_generated_media("book")

        self.assertEqual(orphan_audio.read_bytes(), b"orphan audio")
        self.assertEqual(export_path.read_bytes(), b"orphan export")
        self.assertEqual(self.paths.timeline_json.read_bytes(), timeline_before)

    def test_reset_preserves_split_overrides_and_passes_the_exact_candidate(self) -> None:
        split_overrides = {
            "schema_version": 1,
            "splits": [
                {
                    "id": "split_manual",
                    "source": {
                        "path": "chapter.xhtml",
                        "block_index": 1,
                        "text_start": 0,
                        "text_end": 6,
                    },
                    "parts": ["Hel", "lo."],
                }
            ],
        }
        self._write_current_snapshot(overrides=split_overrides)
        before = self.paths.segment_overrides_json.read_bytes()
        before_signature = segment_override_signature(split_overrides)

        with patch.object(
            project_maintenance_service,
            "bootstrap_document_v2",
            return_value={"status": "ok"},
        ) as bootstrap:
            project_maintenance_service.reset_generated_project_artifacts("book")

        self.assertNotIn(
            self.paths.segment_overrides_json,
            project_maintenance_service._generated_targets(self.paths),
        )
        self.assertEqual(self.paths.segment_overrides_json.read_bytes(), before)
        candidate = bootstrap.call_args.kwargs["candidate_segment_overrides"]
        self.assertEqual(candidate, split_overrides)
        self.assertEqual(segment_override_signature(candidate), before_signature)

    def test_reset_failure_or_corrupt_override_never_loses_override_bytes(self) -> None:
        split_overrides = {
            "schema_version": 1,
            "splits": [
                {
                    "source": {
                        "path": "chapter.xhtml",
                        "block_index": 1,
                        "text_start": 0,
                        "text_end": 6,
                    },
                    "parts": ["Hel", "lo."],
                }
            ],
        }
        self._write_current_snapshot(overrides=split_overrides)
        before = self.paths.segment_overrides_json.read_bytes()

        with patch.object(
            project_maintenance_service,
            "bootstrap_document_v2",
            side_effect=OSError("bootstrap failed"),
        ):
            with self.assertRaisesRegex(OSError, "bootstrap failed"):
                project_maintenance_service.reset_generated_project_artifacts("book")
        self.assertEqual(self.paths.segment_overrides_json.read_bytes(), before)

        self._write_current_snapshot(overrides=split_overrides)
        self.paths.segment_overrides_json.write_text("{bad json", encoding="utf-8")
        corrupt_before = self.paths.segment_overrides_json.read_bytes()
        segments_before = self.paths.segments_jsonl.read_bytes()
        with self.assertRaises(ArtifactReadError):
            project_maintenance_service.reset_generated_project_artifacts("book")
        self.assertEqual(self.paths.segment_overrides_json.read_bytes(), corrupt_before)
        self.assertEqual(self.paths.segments_jsonl.read_bytes(), segments_before)


if __name__ == "__main__":
    unittest.main()
