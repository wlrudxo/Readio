from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.services import (
    project_state_service,
    tts_run_service,
    tts_runtime_service,
    tts_service,
)
from app.services.tts_generation_settings_service import normalize_generation_settings_snapshot
from app.services.tts_run_service import create_tts_manifest, get_tts_manifest



RUBY = {"enabled": True, "corrections": [], "gaiji": {}, "kana_size": []}

class TtsProjectSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base_selected = [
            {
                "segment_no": 1,
                "segment_uid": "seg-1",
                "content_kind": "text",
                "text_kind": "body",
                "text": "hello",
                "tts_text": "hello",
                "speaker": "narrator",
                "skip_tts": False,
                "pause_ms": None,
                "path": "chapter.xhtml",
                "block_index": 0,
            }
        ]
        self.raw_voice_map = {
            "narrator": {
                "speaker_key": "narrator",
                "name": "Narrator",
                "ref_audio": "voice.wav",
            }
        }
        self.rules_snapshot = ({"items": []}, {"items": [], "ruby": RUBY})
        self.settings_snapshot = normalize_generation_settings_snapshot({})
        self.selected = self._annotate(self.base_selected)
        self.input_fingerprint = tts_service._build_tts_input_fingerprint(
            selected=self.selected,
            raw_voice_map=self.raw_voice_map,
            rules_snapshot=self.rules_snapshot,
            generation_settings_snapshot=self.settings_snapshot,
        )

    @staticmethod
    def _annotate(items: list[dict]) -> list[dict]:
        return tts_service.annotate_inter_segment_pauses(
            deepcopy(items),
            same_speaker_pause_ms=250,
            paragraph_break_pause_ms=450,
            speaker_change_pause_ms=500,
        )

    def _publish(self, *, input_project_revision: int = 7) -> dict:
        with patch.object(tts_service, "record_tts_generation_checkpoint"):
            return self._publish_checkpoint(input_project_revision=input_project_revision)

    def _publish_checkpoint(self, *, input_project_revision: int = 7) -> dict:
        return tts_service._publish_tts_generation_checkpoint_if_current(
            book_id="book",
            paths=SimpleNamespace(cache_dir=Path("cache")),
            job_id="job",
            validation_selected=self.selected,
            checkpoint_selected=self.selected,
            raw_voice_map=self.raw_voice_map,
            generation_settings_snapshot=self.settings_snapshot,
            generated_outputs={1: Path("one.wav")},
            input_project_revision=input_project_revision,
            input_fingerprint=self.input_fingerprint,
            same_speaker_pause_ms=250,
            paragraph_break_pause_ms=450,
            speaker_change_pause_ms=500,
        )

    def test_voice_map_only_includes_speakers_in_generation_selection(self) -> None:
        character_cast = {
            "items": [
                {
                    "speaker_key": "narrator",
                    "name": "Narrator",
                    "ref_audio": "voice:narrator",
                },
                {
                    "speaker_key": "late_character",
                    "name": "Late Character",
                    "ref_audio": "voice:missing",
                },
            ]
        }
        with patch.object(
            tts_service,
            "get_character_cast_index",
            return_value={item["speaker_key"]: item for item in character_cast["items"]},
        ), patch.object(
            tts_service,
            "resolve_reference_voice_asset",
            return_value={
                "voice_key": "narrator",
                "ref_audio": "voice:narrator",
                "display_name": "Narrator",
                "asset_revision": 1,
                "asset_fingerprint": "fingerprint",
                "reference_clips": [
                    {
                        "clip_uid": "clip",
                        "path": "C:/voices/clip.wav",
                        "content_sha256": "hash",
                        "duration_ms": 1000,
                    }
                ],
                "ref_wavs": ["C:/voices/clip.wav"],
                "raw_reference_seconds": 1.0,
            },
        ) as resolve:
            voice_map = tts_service._build_raw_voice_map(
                "book",
                selected=self.base_selected,
            )

        resolve.assert_called_once_with("voice:narrator")
        self.assertEqual(set(voice_map), {"narrator"})
        self.assertEqual(voice_map["narrator"]["speaker_key"], "narrator")
        self.assertEqual(voice_map["narrator"]["ref_audio"], "voice:narrator")
        self.assertEqual(voice_map["narrator"]["asset_fingerprint"], "fingerprint")
        self.assertEqual(len(voice_map["narrator"]["reference_clips"]), 1)

    def test_selected_speaker_still_requires_character_cast_entry(self) -> None:
        with (
            patch.object(
                tts_service,
                "get_character_cast_index",
                return_value={},
            ),
            self.assertRaises(HTTPException) as raised,
        ):
            tts_service._build_raw_voice_map(
                "book",
                selected=self.base_selected,
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("narrator", str(raised.exception.detail))

    def test_revision_n_cannot_publish_after_project_moves_to_n_plus_one(self) -> None:
        with (
            patch.object(tts_service, "read_project_revision", return_value=8),
            patch.object(tts_service, "finalize_synthesis_run") as publish,
            self.assertRaises(HTTPException) as raised,
        ):
            self._publish(input_project_revision=7)

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "stale_tts_project_revision")
        self.assertEqual(raised.exception.detail["expected_revision"], 7)
        self.assertEqual(raised.exception.detail["current_revision"], 8)
        publish.assert_not_called()

    def test_same_revision_and_fingerprint_publish_successfully(self) -> None:
        with (
            patch.object(tts_service, "read_project_revision", return_value=7),
            patch.object(tts_service, "resolve_tts_rules", return_value=self.rules_snapshot),
            patch.object(tts_service, "select_generation_items", return_value=self.base_selected),
            patch.object(tts_service, "_build_raw_voice_map", return_value=self.raw_voice_map),
            patch.object(
                tts_service,
                "finalize_synthesis_run",
                return_value={"published_segments": ["one.wav"]},
            ) as publish,
        ):
            result = self._publish()

        publish.assert_called_once()
        self.assertEqual(result["published_segments"], ["one.wav"])

    def test_same_book_lock_is_held_across_canonical_publish(self) -> None:
        observed: dict[str, str] = {}

        def publish_while_locked(*_args: object, **_kwargs: object) -> dict:
            with self.assertRaises(HTTPException) as raised:
                with project_state_service.acquire_project_operation("book", "competing_publish"):
                    pass
            observed["code"] = str(raised.exception.detail["code"])
            return {"published_segments": []}

        with (
            patch.object(tts_service, "read_project_revision", return_value=7),
            patch.object(tts_service, "resolve_tts_rules", return_value=self.rules_snapshot),
            patch.object(tts_service, "select_generation_items", return_value=self.base_selected),
            patch.object(tts_service, "_build_raw_voice_map", return_value=self.raw_voice_map),
            patch.object(
                tts_service,
                "finalize_synthesis_run",
                side_effect=publish_while_locked,
            ),
        ):
            self._publish()

        self.assertEqual(observed["code"], "project_operation_in_progress")

    def test_checkpoint_reuses_snapshot_guard_before_partial_publish(self) -> None:
        paths = SimpleNamespace(cache_dir=Path("cache"))
        with (
            patch.object(tts_service, "read_project_revision", return_value=7),
            patch.object(tts_service, "resolve_tts_rules", return_value=self.rules_snapshot),
            patch.object(tts_service, "select_generation_items", return_value=self.base_selected),
            patch.object(tts_service, "_build_raw_voice_map", return_value=self.raw_voice_map),
            patch.object(
                tts_service,
                "finalize_synthesis_run",
                return_value={"published_segments": ["one.wav"]},
            ) as publish,
            patch.object(tts_service, "record_tts_generation_checkpoint") as record,
        ):
            result = tts_service._publish_tts_generation_checkpoint_if_current(
                book_id="book",
                paths=paths,
                job_id="job",
                validation_selected=self.selected,
                checkpoint_selected=self.selected,
                raw_voice_map=self.raw_voice_map,
                generation_settings_snapshot=self.settings_snapshot,
                generated_outputs={1: Path("one.wav")},
                input_project_revision=7,
                input_fingerprint=self.input_fingerprint,
                same_speaker_pause_ms=250,
                paragraph_break_pause_ms=450,
                speaker_change_pause_ms=500,
            )

        self.assertEqual(result["published_segments"], ["one.wav"])
        publish.assert_called_once()
        record.assert_called_once_with(
            paths=paths,
            job_id="job",
            segment_nos=[1],
            published_segments=["one.wav"],
        )

    def test_label_cast_or_rule_change_blocks_publish_at_same_revision(self) -> None:
        changed_label_items = deepcopy(self.base_selected)
        changed_label_items[0]["speaker"] = "other"
        changed_voice_map = deepcopy(self.raw_voice_map)
        changed_voice_map["narrator"]["ref_audio"] = "new-voice.wav"
        changed_rules = ({"items": [{"id": "changed"}]}, {"items": [], "ruby": RUBY})
        cases = {
            "label": (changed_label_items, self.raw_voice_map, self.rules_snapshot),
            "cast": (self.base_selected, changed_voice_map, self.rules_snapshot),
            "rules": (self.base_selected, self.raw_voice_map, changed_rules),
        }

        for name, (current_items, current_voice_map, current_rules) in cases.items():
            with self.subTest(name=name):
                with (
                    patch.object(tts_service, "read_project_revision", return_value=7),
                    patch.object(tts_service, "resolve_tts_rules", return_value=current_rules),
                    patch.object(tts_service, "select_generation_items", return_value=current_items),
                    patch.object(tts_service, "_build_raw_voice_map", return_value=current_voice_map),
                    patch.object(tts_service, "finalize_synthesis_run") as publish,
                    self.assertRaises(HTTPException) as raised,
                ):
                    self._publish()

                self.assertEqual(raised.exception.status_code, 409)
                self.assertEqual(raised.exception.detail["code"], "stale_tts_project_revision")
                self.assertEqual(
                    raised.exception.detail["stale_reason"],
                    "tts_input_fingerprint_changed",
                )
                publish.assert_not_called()

    def test_non_behavioral_rule_ids_do_not_change_fingerprint(self) -> None:
        first_rules = (
            {"items": [{"id": "generated-a", "mode": "literal", "pattern": "a", "replace": "b"}]},
            {"items": [], "ruby": RUBY},
        )
        second_rules = (
            {"items": [{"id": "generated-b", "mode": "literal", "pattern": "a", "replace": "b"}]},
            {"items": [], "ruby": RUBY},
        )

        first = tts_service._build_tts_input_fingerprint(
            selected=self.selected,
            raw_voice_map=self.raw_voice_map,
            rules_snapshot=first_rules,
            generation_settings_snapshot=self.settings_snapshot,
        )
        second = tts_service._build_tts_input_fingerprint(
            selected=self.selected,
            raw_voice_map=self.raw_voice_map,
            rules_snapshot=second_rules,
            generation_settings_snapshot=self.settings_snapshot,
        )

        self.assertEqual(first, second)

    def test_manifest_and_status_include_input_snapshot_identity(self) -> None:
        with TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "cache"
            run_dir = cache_dir / "run"
            run_dir.mkdir(parents=True)
            manifest = create_tts_manifest(
                cache_dir=cache_dir,
                run_dir=run_dir,
                book_id="book",
                job_id="job",
                selected=self.selected,
                generation_settings=self.settings_snapshot,
                requested_worker_count=1,
                input_project_revision=7,
                input_fingerprint=self.input_fingerprint,
            )

            status = get_tts_manifest(cache_dir=cache_dir, job_id="job")

        self.assertEqual(manifest["input_project_revision"], 7)
        self.assertEqual(manifest["input_fingerprint"], self.input_fingerprint)
        self.assertIsNotNone(status)
        self.assertEqual(status["input_project_revision"], 7)
        self.assertEqual(status["input_fingerprint"], self.input_fingerprint)

    def test_lifecycle_forwards_snapshot_identity_to_manifest(self) -> None:
        paths = SimpleNamespace(cache_dir=Path("cache"), runtime_cache_dir=Path("cache"))
        run_dir = Path("cache/run")
        with (
            patch.object(
                tts_run_service,
                "get_book_paths",
                return_value=paths,
            ),
            patch.object(
                tts_run_service,
                "create_tts_job_dir",
                return_value=run_dir,
            ),
            patch.object(tts_run_service, "create_tts_manifest") as create_manifest,
            patch.object(
                tts_run_service.TTS_JOB_REGISTRY,
                "attach_cancel_flag",
            ),
        ):
            context = tts_run_service.start_tts_generation_run(
                book_id="book",
                job_id="job",
                selected=self.selected,
                generation_settings=self.settings_snapshot,
                requested_worker_count=1,
                input_project_revision=7,
                input_fingerprint=self.input_fingerprint,
            )

        self.assertEqual(context.run_dir, run_dir)
        self.assertEqual(create_manifest.call_args.kwargs["input_project_revision"], 7)
        self.assertEqual(
            create_manifest.call_args.kwargs["input_fingerprint"],
            self.input_fingerprint,
        )

    def test_stream_error_preserves_stale_revision_details(self) -> None:
        stale = tts_service._stale_tts_project_error(
            book_id="book",
            expected_revision=7,
            current_revision=8,
            expected_fingerprint="before",
            current_fingerprint=None,
            stale_reason="project_revision_changed",
        )
        with patch.object(tts_service, "_generate_synthesis_events", side_effect=stale):
            [line] = list(tts_service.stream_synthesize_selection("book"))

        event = json.loads(line)
        self.assertEqual(event["code"], "stale_tts_project_revision")
        self.assertEqual(event["expected_revision"], 7)
        self.assertEqual(event["current_revision"], 8)

    def test_failed_manifest_preserves_stale_error_code_and_detail(self) -> None:
        stale = tts_service._stale_tts_project_error(
            book_id="book",
            expected_revision=7,
            current_revision=8,
            expected_fingerprint="before",
            current_fingerprint=None,
            stale_reason="project_revision_changed",
        )
        with TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "cache"
            run_dir = cache_dir / "run"
            run_dir.mkdir(parents=True)
            create_tts_manifest(
                cache_dir=cache_dir,
                run_dir=run_dir,
                book_id="book",
                job_id="job",
                selected=self.selected,
                generation_settings=self.settings_snapshot,
                requested_worker_count=1,
                input_project_revision=7,
                input_fingerprint="before",
            )
            with patch.object(
                tts_run_service,
                "get_book_paths",
                return_value=SimpleNamespace(cache_dir=cache_dir, runtime_cache_dir=cache_dir),
            ):
                tts_run_service.mark_tts_generation_run_failed(
                    book_id="book",
                    job_id="job",
                    run_dir=run_dir,
                    error=stale,
                )
            status = get_tts_manifest(cache_dir=cache_dir, job_id="job")

        self.assertIsNotNone(status)
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["error"]["code"], "stale_tts_project_revision")
        self.assertEqual(status["error"]["detail"]["expected_revision"], 7)


class TtsSeedRegressionTests(unittest.TestCase):
    def test_parallel_worker_preserves_zero_seed_base(self) -> None:
        captured: dict[str, object] = {}
        completions: list[dict] = []

        class FakeWorker:
            worker_id = 1

            def configure(self, _payload: dict) -> None:
                return None

            def synthesize_batch(self, payload: dict) -> dict:
                captured.update(payload["batch_segments"][0])
                return {"results": [{"segment_no": 1, "output_wav": captured["output_wav"]}]}

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            voice_map_path = root / "voice-map.json"
            voice_map_path.write_text(
                json.dumps(
                    {
                        "narrator": {
                            "ref_wavs": ["voice.wav"],
                            "reference_clips": [{"clip_uid": "clip", "content_sha256": "hash"}],
                            "runtime_fingerprint": "a" * 64,
                        }
                    }
                ),
                encoding="utf-8",
            )
            manager = tts_runtime_service.IrodoriWorkerPoolManager()
            with patch.object(manager, "ensure_minimum_pool", return_value=[FakeWorker()]):
                list(
                    manager.iter_synthesize_segments(
                        worker_count=1,
                        base_payload={
                            "checkpoint": "Aratako/Irodori-TTS-v5-Small",
                            "voice_map": str(voice_map_path),
                            "output_dir": str(root / "output"),
                            "reference_cache_dir": str(root / "reference-cache"),
                            "seed_base": 0,
                        },
                        items=[{"segment_no": 1, "speaker": "narrator"}],
                        cancel_flag_path=root / "cancel.requested",
                        on_segment_complete=completions.append,
                    )
                )

        self.assertEqual(captured["seed"], 0)
        self.assertEqual(completions[0]["segment_no"], 1)
        self.assertEqual(completions[0]["output_wav"], captured["output_wav"])


if __name__ == "__main__":
    unittest.main()


def test_silence_only_publishes_without_a_cast_or_worker(tmp_path, monkeypatch):
    from app.services import project_service, timeline_service
    from app.utils.files import write_json

    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    monkeypatch.setattr(tts_runtime_service, "LOCAL_TTS_WORK_DIR", tmp_path / "tts_jobs")
    paths = project_service.ensure_project_dirs("silence")
    write_json(paths.book_json, {"id": "silence", "title": "Silence"})
    selected = [dict(segment_no=n, segment_uid=f"seg-{n}", speaker=None, text="*", skip_tts=True,
                     pause_ms=1200) for n in (1, 2)]
    monkeypatch.setattr(tts_service, "select_generation_items", lambda *a, **kw: selected)
    monkeypatch.setattr(tts_service, "resolve_tts_rules", lambda book: ({}, {"ruby": RUBY}))
    with patch.object(tts_runtime_service.PARALLEL_WORKER_MANAGER, "ensure_minimum_pool") as prepare:
        events = list(tts_service._generate_synthesis_events("silence"))
    prepare.assert_not_called()
    assert events[-1]["result"]["skip_count"] == 2
    assert events[-1]["result"]["synthesized_count"] == 0
    assert [x["duration_ms"] for x in timeline_service.get_timeline("silence")["items"]] == [1200, 1200]
    assert not list(paths.audio_segments_dir.glob("*.wav"))
