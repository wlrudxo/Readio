from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.services import document_v2_bootstrap_service as bootstrap_service
from app.services import generated_artifact_preservation_service as preservation_service
from app.services import project_service
from app.services import project_maintenance_service
from app.services import project_state_service
from app.services import reader_document_service
from app.services import segment_override_service
from app.services import project_snapshot_service
from app.services import label_service
from app.services.project_snapshot_service import document_v2_transaction_dirs
from app.services.project_state_service import PROJECT_STATE_SCHEMA_VERSION
from app.services.reader_cache_service import is_reader_cache_fresh, write_reader_cache
from app.services.segment_identity_service import build_segment_uid
from app.services.segment_v2_service import hydrate_segments
from app.services.segmentation_ruleset_service import (
    build_segment_manifest,
    DEFAULT_SEGMENTATION_SETTINGS,
    current_segmentation_ruleset,
)
from app.utils.files import ArtifactReadError, read_json, write_json
from app.utils.jsonl import write_jsonl


_module_local_cache_temp: TemporaryDirectory[str] | None = None
_module_local_cache_patch = None


def setUpModule() -> None:
    global _module_local_cache_temp, _module_local_cache_patch
    _module_local_cache_temp = TemporaryDirectory()
    _module_local_cache_patch = patch.object(
        project_service,
        "LOCAL_PROJECT_WORKSPACE_ROOT",
        Path(_module_local_cache_temp.name) / "local-projects",
    )
    _module_local_cache_patch.start()


def tearDownModule() -> None:
    if _module_local_cache_patch is not None:
        _module_local_cache_patch.stop()
    if _module_local_cache_temp is not None:
        _module_local_cache_temp.cleanup()


def _model_and_segments() -> tuple[dict, list[dict]]:
    text = "Hello."
    model = {
        "schema_version": 2,
        "chapter_schema_version": 1,
        "metadata": {"title": "Book", "author": "Author", "language": "en"},
        "toc": [{"path": "chapter.xhtml", "href": "chapter.xhtml", "title": "Chapter"}],
        "reader_chapters": [
            {
                "index": 1,
                "reader_chapter_index": 0,
                "chapter_uid": "ch_test",
                "block_index": 0,
                "path": "chapter.xhtml",
                "href": "chapter.xhtml",
                "title": "Chapter",
            }
        ],
        "spine": [
            {
                "path": "chapter.xhtml",
                "role": "body",
                "include_in_reader": True,
                "include_in_segments": True,
                "blocks": [
                    {
                        "block_index": 1,
                        "content_kind": "text",
                        "text_kind": "body",
                        "text": text,
                    }
                ],
            }
        ],
    }
    segment = {
        "segment_no": 1,
        "chapter_uid": "ch_test",
        "text": text,
        "text_kind": "body",
        "source": {
            "path": "chapter.xhtml",
            "block_index": 1,
            "sentence_index": 1,
            "text_start": 0,
            "text_end": len(text),
        },
    }
    segments = hydrate_segments([{**segment, "segment_uid": build_segment_uid(segment)}], model)
    return model, segments


class DocumentV2FilesystemTransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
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
            self.paths.project_state_json,
            {
                "schema_version": PROJECT_STATE_SCHEMA_VERSION,
                "project_revision": 3,
                "updated_at": None,
                "last_operation": None,
            },
        )

    def _prepared(self) -> bootstrap_service._PreparedDocumentV2Rebuild:
        model, segments = _model_and_segments()
        overrides = {"schema_version": 1, "splits": []}
        next_state = {
            "schema_version": PROJECT_STATE_SCHEMA_VERSION,
            "project_revision": 4,
            "updated_at": "now",
            "last_operation": "document_v2_rebuild",
        }
        return bootstrap_service._PreparedDocumentV2Rebuild(
            book_id="book",
            paths=self.paths,
            expected_revision=3,
            next_project_state=next_state,
            model=model,
            model_changed=True,
            segments=segments,
            segment_manifest=build_segment_manifest(
                segments=segments,
                document_model=model,
                segment_overrides=overrides,
                segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
            ),
            segment_overrides=overrides,
            preservation={
                "speaker_labels": [],
                "timeline": {"items": []},
                "stale_audio_uids": ["seg_deadbeef0000"],
                "result": {
                    "speaker_labels": {"preserved_count": 0, "inherited_count": 0, "dropped_count": 0},
                    "timeline": {"preserved_count": 0, "dropped_count": 0},
                },
            },
            book={"id": "book", "title": "Book", "favorite": False, "metadata": {}, "library": {}},
            reader_document={
                "_cache_version": 16,
                "_source_mtimes": {"epub": None},
                "project_revision": 4,
                "position_scheme": "spine-block-segment-v2-reader-model",
                "sections": [],
            },
        )

    def _seed_original_targets(self, prepared: bootstrap_service._PreparedDocumentV2Rebuild) -> dict[Path, bytes | None]:
        originals: dict[Path, bytes | None] = {}
        for index, (_name, target, _kind, _value) in enumerate(
            bootstrap_service._candidate_artifact_values(prepared)
        ):
            if target == self.paths.project_state_json:
                originals[target] = target.read_bytes()
                continue
            if index % 3 == 0:
                originals[target] = None
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(f"original-{index}".encode("utf-8"))
            originals[target] = target.read_bytes()
        return originals

    def test_replace_failure_restores_every_target_and_keeps_audio(self) -> None:
        prepared = self._prepared()
        originals = self._seed_original_targets(prepared)
        self.paths.viewer_document_cache_json.write_bytes(b"original reader cache")
        stale_audio = self.paths.audio_segments_dir / "seg_deadbeef0000_narrator.wav"
        stale_audio.write_bytes(b"valuable audio")
        transaction_dir, artifacts = bootstrap_service._stage_document_v2_transaction(prepared)
        real_replace = bootstrap_service._replace_staged_file
        calls = 0
        restoration_order: list[Path] = []
        real_restore = bootstrap_service.restore_backup_file

        def fail_fifth_replace(staged: Path, target: Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 5:
                raise OSError("injected replace failure")
            real_replace(staged, target)

        def record_restore(backup: Path, target: Path) -> None:
            restoration_order.append(target)
            real_restore(backup, target)

        with (
            patch.object(bootstrap_service, "_replace_staged_file", side_effect=fail_fifth_replace),
            patch.object(bootstrap_service, "restore_backup_file", side_effect=record_restore),
        ):
            with self.assertRaisesRegex(OSError, "injected replace failure"):
                bootstrap_service._commit_document_v2_transaction(prepared, transaction_dir, artifacts)

        for target, original in originals.items():
            if original is None:
                self.assertFalse(target.exists(), target)
            else:
                self.assertEqual(target.read_bytes(), original, target)
        self.assertEqual(project_state_service.read_project_revision("book"), 3)
        self.assertEqual(restoration_order[-1], self.paths.project_state_json)
        self.assertEqual(stale_audio.read_bytes(), b"valuable audio")
        self.assertFalse(bootstrap_service._transaction_root(self.paths).exists())
        self.assertEqual(self.paths.viewer_document_cache_json.read_bytes(), b"original reader cache")

    def test_local_cache_failure_does_not_roll_back_committed_snapshot(self) -> None:
        prepared = self._prepared()
        with (
            patch.object(bootstrap_service, "load_book", return_value=prepared.book),
            patch.object(bootstrap_service, "_prepare_document_v2_rebuild", return_value=prepared),
            patch.object(bootstrap_service, "write_reader_cache", side_effect=OSError("cache disk full")),
        ):
            with self.assertRaisesRegex(OSError, "cache disk full"):
                bootstrap_service.bootstrap_document_v2("book")
        self.assertEqual(project_state_service.read_project_revision("book"), 4)
        self.assertEqual(read_json(self.paths.book_json), prepared.book)
        self.assertFalse(bootstrap_service._transaction_root(self.paths).exists())
        self.assertFalse((self.paths.project_dir / "cache").exists())

    def test_success_replaces_state_last_and_audio_cleanup_is_post_commit(self) -> None:
        prepared = self._prepared()
        self._seed_original_targets(prepared)
        stale_audio = self.paths.audio_segments_dir / "seg_deadbeef0000_narrator.wav"
        stale_audio.write_bytes(b"stale")
        transaction_dir, artifacts = bootstrap_service._stage_document_v2_transaction(prepared)
        replacement_order: list[Path] = []
        real_replace = bootstrap_service._replace_staged_file

        def record_replace(staged: Path, target: Path) -> None:
            replacement_order.append(target)
            real_replace(staged, target)

        with patch.object(bootstrap_service, "_replace_staged_file", side_effect=record_replace):
            bootstrap_service._commit_document_v2_transaction(prepared, transaction_dir, artifacts)

        self.assertEqual(replacement_order[-1], self.paths.project_state_json)
        self.assertEqual(project_state_service.read_project_revision("book"), 4)
        self.assertTrue(stale_audio.exists(), "commit must not delete audio")
        cleanup = bootstrap_service._cleanup_committed_audio(prepared)
        self.assertEqual(cleanup["deleted_audio_files"], 1)
        self.assertFalse(stale_audio.exists())

    def test_compressed_snapshot_and_navigation_survive_a_fresh_process(self) -> None:
        prepared = self._prepared()
        uid = prepared.segments[0]["segment_uid"]
        prepared.reader_document["segment_uid_index"] = {
            uid: {"segmentNo": 1, "path": "chapter.xhtml", "blockIndex": 1},
        }
        transaction_dir, artifacts = bootstrap_service._stage_document_v2_transaction(prepared)
        bootstrap_service._commit_document_v2_transaction(prepared, transaction_dir, artifacts)
        write_reader_cache("book", "viewer_document.json.gz", prepared.reader_document)
        script = """
import json, sys
from pathlib import Path
from app.services import project_service
from app.services.project_snapshot_service import require_current_project_snapshot
from app.services.reader_cache_service import read_reader_cache
from app.utils.files import read_json
project_service.PROJECTS_DIR = Path(sys.argv[1])
project_service.LOCAL_PROJECT_WORKSPACE_ROOT = Path(sys.argv[2])
paths = project_service.get_book_paths('book')
snapshot = require_current_project_snapshot('book')
print(json.dumps({'model': snapshot['document_model'], 'segments': snapshot['segments'],
                  'reader': read_reader_cache('book', 'viewer_document.json.gz')}))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.projects_dir), str(self.paths.workspace_dir.parent)],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            capture_output=True, text=True, check=True,
        )
        restored = json.loads(result.stdout)
        self.assertEqual(restored, {
            "model": prepared.model, "segments": prepared.segments,
            "reader": prepared.reader_document,
        })
        for path in (self.paths.document_model_json, self.paths.segments_jsonl, self.paths.viewer_document_cache_json):
            self.assertEqual(path.suffix, ".gz")
            self.assertFalse(path.with_suffix("").exists())

    def test_next_explicit_rebuild_recovers_prepared_partial_swap(self) -> None:
        prepared = self._prepared()
        originals = self._seed_original_targets(prepared)
        transaction_dir, artifacts = bootstrap_service._stage_document_v2_transaction(prepared)
        for artifact in artifacts[:3]:
            bootstrap_service._replace_staged_file(artifact.staged, artifact.target)

        self.assertEqual(len(document_v2_transaction_dirs(self.paths)), 1)
        recovered = bootstrap_service._recover_incomplete_transactions("book", self.paths)

        self.assertEqual(recovered[0]["action"], "rolled_back")
        for target, original in originals.items():
            if original is None:
                self.assertFalse(target.exists(), target)
            else:
                self.assertEqual(target.read_bytes(), original, target)
        self.assertEqual(project_state_service.read_project_revision("book"), 3)

class ProjectRevisionAndLockTests(unittest.TestCase):
    def test_same_book_lock_fails_fast_but_other_book_is_independent(self) -> None:
        with project_state_service.acquire_project_operation("book", "first"):
            with self.assertRaises(HTTPException) as raised:
                with project_state_service.acquire_project_operation("book", "second"):
                    pass
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(raised.exception.detail["code"], "project_operation_in_progress")
            with project_state_service.acquire_project_operation("other-book", "second"):
                pass

    def test_existing_invalid_project_state_fails_closed_with_path(self) -> None:
        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                paths.project_state_json.write_text(
                    '{"schema_version":1,"project_revision":true}',
                    encoding="utf-8",
                )
                with self.assertRaises(ArtifactReadError) as raised:
                    project_state_service.read_project_revision("book")
                self.assertIn(str(paths.project_state_json), str(raised.exception))

    def test_reader_cache_rev_n_cannot_clobber_rev_n_plus_one_rebuild(self) -> None:
        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                model, segments = _model_and_segments()
                overrides = {"schema_version": 1, "splits": []}
                write_json(paths.book_json, {"id": "book", "project_revision": 1})
                write_json(paths.document_model_json, model)
                write_jsonl(paths.segments_jsonl, segments)
                write_json(paths.segment_overrides_json, overrides)
                write_json(paths.segment_manifest_json, build_segment_manifest(
                    segments=segments, document_model=model, segment_overrides=overrides,
                    segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
                ))
                write_json(
                    paths.project_state_json,
                    {
                        "schema_version": PROJECT_STATE_SCHEMA_VERSION,
                        "project_revision": 1,
                        "updated_at": None,
                        "last_operation": None,
                    },
                )
                reader_entered = threading.Event()
                allow_reader_to_finish = threading.Event()
                rebuild_attempting = threading.Event()
                rebuild_acquired = threading.Event()
                errors: list[BaseException] = []

                def fake_build(_book_id: str, *, project_revision: int) -> dict:
                    self.assertEqual(project_revision, 1)
                    reader_entered.set()
                    if not allow_reader_to_finish.wait(2):
                        raise TimeoutError("reader test gate timed out")
                    return {
                        "_cache_version": reader_document_service.VIEWER_DOCUMENT_CACHE_VERSION,
                        "_source_mtimes": {"epub": None},
                        "project_revision": 1,
                        "position_scheme": "spine-block-segment-v2-reader-model",
                        "sections": [],
                    }

                def run_reader() -> None:
                    try:
                        reader_document_service.build_reader_document("book")
                    except BaseException as exc:
                        errors.append(exc)

                def run_rebuild_commit() -> None:
                    try:
                        rebuild_attempting.set()
                        with project_state_service.acquire_project_operation(
                            "book", "test_rebuild", blocking=True
                        ):
                            rebuild_acquired.set()
                            write_json(
                                paths.project_state_json,
                                {
                                    "schema_version": PROJECT_STATE_SCHEMA_VERSION,
                                    "project_revision": 2,
                                    "updated_at": None,
                                    "last_operation": "test_rebuild",
                                },
                            )
                            write_json(
                                paths.viewer_document_cache_json,
                                {
                                    "_cache_version": reader_document_service.VIEWER_DOCUMENT_CACHE_VERSION,
                                    "_source_mtimes": {"epub": None},
                                    "project_revision": 2,
                                    "position_scheme": "spine-block-segment-v2-reader-model",
                                    "sections": [],
                                },
                            )
                    except BaseException as exc:
                        errors.append(exc)

                with patch.object(
                    reader_document_service,
                    "_build_reader_document_uncached",
                    side_effect=fake_build,
                ):
                    reader_thread = threading.Thread(target=run_reader)
                    reader_thread.start()
                    self.assertTrue(reader_entered.wait(2))
                    rebuild_thread = threading.Thread(target=run_rebuild_commit)
                    rebuild_thread.start()
                    self.assertTrue(rebuild_attempting.wait(2))
                    self.assertFalse(rebuild_acquired.wait(0.05))
                    allow_reader_to_finish.set()
                    reader_thread.join(2)
                    rebuild_thread.join(2)

                self.assertFalse(reader_thread.is_alive())
                self.assertFalse(rebuild_thread.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(read_json(paths.viewer_document_cache_json)["project_revision"], 2)


class CandidateAndCorruptArtifactTests(unittest.TestCase):
    def test_initial_labels_without_old_segments_are_preserved_by_segment_no(self) -> None:
        _model, new_segments = _model_and_segments()
        plan = preservation_service._build_remapped_speaker_labels_by_uid(
            [{"segment_no": 1, "speaker": "narrator"}],
            [],
            new_segments,
        )
        self.assertEqual(plan["items"], [{"segment_no": 1, "speaker": "narrator"}])
        self.assertEqual(plan["result"]["dropped_count"], 0)

        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                with (
                    patch.object(
                        bootstrap_service,
                        "read_speaker_labels",
                        return_value=[{"segment_no": 1, "speaker": "narrator"}],
                    ),
                    patch.object(bootstrap_service, "read_timeline_for_preservation", return_value={"items": []}),
                ):
                    bootstrap_service.validate_existing_identity_dependencies("book", paths, [])

    def test_book_candidate_does_not_probe_canonical_readiness(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with (
                patch.object(project_service, "PROJECTS_DIR", root / "synced"),
                patch.object(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", root / "local"),
            ):
                paths = project_service.get_book_paths("book")
            with patch.object(project_service, "_has_file_content", side_effect=AssertionError("live read")):
                candidate = project_service.build_book_record_candidate(
                    "book",
                    "Book",
                    paths=paths,
                    existing={"metadata": {}, "library": {}},
                    document_model_ready=True,
                    segments_ready=True,
                    reader_document_ready=True,
                    speaker_labels_ready=True,
                    timeline_ready=True,
                    has_epub=True,
                    character_cast_ready=False,
                )

    def test_reader_candidate_uses_only_passed_snapshot(self) -> None:
        model, nested_segments = _model_and_segments()
        from app.services.segment_service import flatten_v2_segment_items

        segments = flatten_v2_segment_items(nested_segments)
        source_html = {"chapter.xhtml": "<html><body><p>Hello.</p></body></html>"}
        book = {"id": "book", "title": "Book", "project_revision": 7, "metadata": {}}
        with (
            patch.object(
                reader_document_service,
                "require_current_project_snapshot",
                side_effect=AssertionError("canonical snapshot read"),
            ),
            patch.object(reader_document_service, "write_reader_cache", side_effect=AssertionError("canonical write")),
            patch.object(reader_document_service, "get_book_paths", return_value=SimpleNamespace()),
            patch.object(reader_document_service, "ensure_epub_contents", return_value=Path(self.id())),
        ):
            viewer = reader_document_service.build_viewer_payload_candidate(
                book_id="book",
                book=book,
                document_model=model,
                segment_items=segments,
                source_html_by_path=source_html,
            )
            reader = reader_document_service.build_reader_document_candidate(
                book_id="book",
                viewer_payload=viewer,
                segment_items=segments,
                source_html_by_path=source_html,
                project_revision=7,
            )
        self.assertEqual(reader["project_revision"], 7)
        self.assertEqual(reader["book"]["project_revision"], 7)

    def test_revision_change_invalidates_reader_cache_even_when_mtime_matches(self) -> None:
        cached = {
            "_cache_version": 16,
            "_source_mtimes": {"epub": 10, "document_model": 20, "segments": 30},
            "project_revision": 4,
        }
        source_mtimes = {"epub": 10, "document_model": 20, "segments": 30}
        self.assertTrue(
            is_reader_cache_fresh(
                cached,
                cache_version=16,
                source_mtimes=source_mtimes,
                project_revision=4,
            )
        )
        self.assertFalse(
            is_reader_cache_fresh(
                cached,
                cache_version=16,
                source_mtimes=source_mtimes,
                project_revision=5,
            )
        )

    def test_corrupt_label_duplicate_and_empty_speaker_fail_with_source_line(self) -> None:
        with TemporaryDirectory() as temp_dir:
            labels_path = Path(temp_dir) / "speaker_labels.tsv"
            cases = [
                ("segment_no\tspeaker\n1\tnarrator\n\n1\theroine\n", "line 4"),
                ("segment_no\tspeaker\n1\t   \n", "line 2"),
            ]
            for content, expected_line in cases:
                with self.subTest(expected_line=expected_line):
                    labels_path.write_text(content, encoding="utf-8")
                    before = labels_path.read_bytes()
                    with (
                        patch.object(label_service, "load_book"),
                        patch.object(
                            label_service,
                            "get_book_paths",
                            return_value=SimpleNamespace(speaker_labels_tsv=labels_path),
                        ),
                    ):
                        with self.assertRaises(ArtifactReadError) as raised:
                            label_service.read_speaker_labels("book")
                    self.assertIn(expected_line, str(raised.exception))
                    self.assertEqual(labels_path.read_bytes(), before)

    def test_timeline_preservation_keeps_unresolved_diagnostics(self) -> None:
        unresolved = [{"segment_uid": "seg_missing", "unresolved_reason": "legacy"}]
        plan = preservation_service._build_pruned_timeline_by_uid(
            {"items": [], "unresolved_items": unresolved},
            new_segments=[],
        )
        self.assertEqual(plan["payload"]["unresolved_items"], unresolved)

        with TemporaryDirectory() as temp_dir:
            timeline_path = Path(temp_dir) / "timeline.json"
            timeline_path.write_text(
                '{"items":[],"unresolved_items":{}}',
                encoding="utf-8",
            )
            with patch.object(
                preservation_service,
                "get_book_paths",
                return_value=SimpleNamespace(timeline_json=timeline_path),
            ):
                with self.assertRaises(ArtifactReadError):
                    preservation_service.read_timeline_for_preservation("book")

    def test_timeline_and_audio_with_missing_labels_abort_before_cleanup(self) -> None:
        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                paths.timeline_json.write_bytes(b'{"items":[{"segment_uid":"seg_old"}]}')
                audio = paths.audio_segments_dir / "seg_old_narrator.wav"
                audio.write_bytes(b"valuable audio")
                timeline_before = paths.timeline_json.read_bytes()
                with (
                    patch.object(bootstrap_service, "read_speaker_labels", return_value=[]),
                    patch.object(
                        bootstrap_service,
                        "read_timeline_for_preservation",
                        return_value={"items": [{"segment_uid": "seg_old"}]},
                    ),
                ):
                    with self.assertRaises(ArtifactReadError):
                        bootstrap_service.validate_existing_identity_dependencies(
                            "book",
                            paths,
                            [{"segment_no": 1, "segment_uid": "seg_old"}],
                        )
                self.assertEqual(paths.timeline_json.read_bytes(), timeline_before)
                self.assertEqual(audio.read_bytes(), b"valuable audio")

    def test_missing_segments_with_dependents_abort_without_touching_artifacts(self) -> None:
        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                paths.speaker_labels_tsv.write_bytes(b"segment_no\tspeaker\n1\tnarrator\n")
                paths.timeline_json.write_bytes(b'{"items":[{"segment_uid":"seg_old"}]}')
                audio = paths.audio_segments_dir / "seg_old_narrator.wav"
                audio.write_bytes(b"valuable audio")
                before = {
                    path: path.read_bytes()
                    for path in (
                        paths.speaker_labels_tsv,
                        paths.timeline_json,
                        audio,
                    )
                }
                with (
                    patch.object(
                        bootstrap_service,
                        "read_speaker_labels",
                        return_value=[{"segment_no": 1, "speaker": "narrator"}],
                    ),
                    patch.object(
                        bootstrap_service,
                        "read_timeline_for_preservation",
                        return_value={"items": [{"segment_uid": "seg_old"}]},
                    ),
                ):
                    with self.assertRaises(ArtifactReadError):
                        bootstrap_service.validate_existing_identity_dependencies("book", paths, [])
                for path, content in before.items():
                    self.assertEqual(path.read_bytes(), content)


class CanonicalMutationLockTests(unittest.TestCase):
    def _assert_same_book_lock_is_held(self, operation: str) -> None:
        with self.assertRaises(HTTPException) as raised:
            with project_state_service.acquire_project_operation("book", operation, blocking=False):
                pass
        self.assertEqual(raised.exception.detail["code"], "project_operation_in_progress")

    def test_label_replace_and_apply_hold_lock_across_write(self) -> None:
        def write_probe(_book_id: str, items: list[dict]) -> list[dict]:
            self._assert_same_book_lock_is_held("competing_rebuild")
            return items

        with patch.object(label_service, "_write_speaker_labels_unlocked", side_effect=write_probe):
            label_service.write_speaker_labels("book", [{"segment_no": 1, "speaker": "narrator"}])

        with (
            patch.object(label_service, "validate_speaker_label_items", side_effect=lambda _book, items, **_kwargs: items),
            patch.object(label_service, "read_speaker_labels", return_value=[]),
            patch.object(label_service, "_write_speaker_labels_unlocked", side_effect=write_probe),
        ):
            label_service.apply_speaker_labels(
                "book",
                [{"segment_no": 1, "speaker": "narrator"}],
            )

    def test_book_metadata_and_favorite_hold_lock_across_read_modify_write(self) -> None:
        book = {
            "id": "book",
            "title": "Book",
            "metadata": {},
            "project_revision": 3,
        }

        def load_probe(_book_id: str, **_kwargs: object) -> dict:
            self._assert_same_book_lock_is_held("competing_rebuild")
            return book

        def write_probe(_path: Path, _payload: dict) -> None:
            self._assert_same_book_lock_is_held("competing_rebuild")

        with (
            patch.object(
                project_service,
                "get_book_paths",
                return_value=SimpleNamespace(book_json=Path("book.json")),
            ),
            patch.object(project_service, "load_book", side_effect=load_probe),
            patch.object(project_service, "write_json", side_effect=write_probe),
        ):
            project_service.update_book_metadata("book", {"author": "Author"})
            project_service.update_book_favorite("book", True)


class ResetGeneratedArtifactsTests(unittest.TestCase):
    def test_reset_passes_old_segments_to_locked_bootstrap(self) -> None:
        with TemporaryDirectory() as temp_dir:
            projects_dir = Path(temp_dir) / "projects"
            with patch.object(project_service, "PROJECTS_DIR", projects_dir):
                paths = project_service.ensure_project_dirs("book")
                _model, old_segments = _model_and_segments()
                with (
                    patch.object(
                        project_maintenance_service,
                        "load_book",
                        return_value={"id": "book", "title": "Book"},
                    ),
                    patch.object(
                        project_maintenance_service,
                        "recover_incomplete_document_v2_transactions",
                        return_value=[],
                    ),
                    patch.object(
                        project_maintenance_service,
                        "get_book_paths",
                        return_value=paths,
                    ),
                    patch.object(
                        project_maintenance_service,
                        "read_segments",
                        return_value=old_segments,
                    ),
                    patch.object(
                        project_maintenance_service,
                        "read_segment_overrides",
                        return_value={"schema_version": 1, "splits": []},
                    ),
                    patch.object(
                        project_maintenance_service,
                        "validate_existing_identity_dependencies",
                    ),
                    patch.object(project_maintenance_service, "_remove_path", return_value=None),
                    patch.object(project_maintenance_service, "ensure_project_dirs", return_value=paths),
                    patch.object(
                        project_maintenance_service,
                        "bootstrap_document_v2",
                        return_value={"status": "ok"},
                    ) as bootstrap,
                ):
                    project_maintenance_service.reset_generated_project_artifacts("book")

                self.assertIs(
                    bootstrap.call_args.kwargs["previous_segments_snapshot"],
                    old_segments,
                )
                self.assertEqual(
                    bootstrap.call_args.kwargs["candidate_segment_overrides"],
                    {"schema_version": 1, "splits": []},
                )
                self.assertTrue(bootstrap.call_args.kwargs["operation_lock_acquired"])


class AtomicSplitOverrideTests(unittest.TestCase):
    def test_failed_rebuild_never_writes_candidate_override_first(self) -> None:
        original_segment = {
            "segment_no": 1,
            "segment_uid": "seg_123456789abc",
            "text": "Hello.",
            "content_kind": "text",
            "source": {
                "path": "chapter.xhtml",
                "block_index": 1,
                "text_start": 0,
                "text_end": 6,
            },
        }
        with (
            patch.object(segment_override_service, "load_book"),
            patch.object(
                bootstrap_service,
                "recover_incomplete_document_v2_transactions",
                return_value=[],
            ),
            patch.object(
                project_snapshot_service,
                "require_current_project_snapshot",
                return_value={
                    "segments": [original_segment],
                    "segment_overrides": {"schema_version": 1, "splits": []},
                    "document_model": {},
                },
            ),
            patch.object(bootstrap_service, "bootstrap_document_v2", side_effect=OSError("rebuild failed")) as rebuild,
        ):
            with self.assertRaisesRegex(OSError, "rebuild failed"):
                segment_override_service.add_segment_split_overrides(
                    "book",
                    [{"segment_no": 1, "parts": ["Hel", "lo."]}],
                )

        self.assertEqual(rebuild.call_args.kwargs["candidate_segment_overrides"]["splits"][0]["parts"], ["Hel", "lo."])
        self.assertTrue(rebuild.call_args.kwargs["operation_lock_acquired"])


if __name__ == "__main__":
    unittest.main()
