from __future__ import annotations

import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app.services import (
    tts_run_service,
    tts_runtime_service,
    tts_service,
)
from app.services.tts_run_service import TtsCheckpointCoordinator
from app.services.tts_run_service import (
    create_tts_manifest,
    get_tts_manifest,
    update_tts_manifest,
)


class TtsCheckpointCoordinatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.selected = [
            {"segment_no": 1, "skip_tts": False},
            {"segment_no": 2, "skip_tts": True},
            {"segment_no": 3, "skip_tts": False},
        ]
        self.published: list[tuple[list[int], dict[int, Path]]] = []

    def _publisher(self, selected: list[dict], outputs: dict[int, Path]) -> dict:
        self.published.append(
            ([int(item["segment_no"]) for item in selected], dict(outputs))
        )
        return {"published_segments": [str(path) for path in outputs.values()]}

    def _coordinator(self, clock, publisher=None) -> TtsCheckpointCoordinator:
        return TtsCheckpointCoordinator(
            selected=self.selected,
            publisher=publisher or self._publisher,
            time_interval_sec=120,
            clock=clock,
        )

    def test_flush_publishes_in_selection_order(self) -> None:
        coordinator = self._coordinator(lambda: 0)

        coordinator.record_segment_completion({"segment_no": 2, "skipped_tts": True})
        coordinator.record_segment_completion({"segment_no": 1, "output_wav": "one.wav"})
        self.assertEqual(self.published, [])
        coordinator.flush()

        self.assertEqual(self.published, [([1, 2], {1: Path("one.wav")})])
        self.assertEqual(coordinator.checkpoint_count, 1)
        self.assertEqual(coordinator.checkpointed_segment_nos, {1, 2})
        self.assertEqual(coordinator.published_segments, ["one.wav"])
        self.assertEqual(coordinator.pending_count, 0)

    def test_should_flush_is_paced_by_time(self) -> None:
        now = [0.0]
        coordinator = self._coordinator(lambda: now[0])

        for segment_no, output in ((1, "one.wav"), (2, None), (3, "three.wav")):
            event = {"segment_no": segment_no}
            if output:
                event["output_wav"] = output
            coordinator.record_segment_completion(event)

        self.assertFalse(coordinator.should_flush)
        now[0] = 121.0
        self.assertTrue(coordinator.should_flush)
        coordinator.flush()
        self.assertFalse(coordinator.should_flush)
        self.assertEqual(coordinator.checkpointed_segment_nos, {1, 2, 3})

    def test_failed_publish_keeps_pending_completion(self) -> None:
        def fail(_selected: list[dict], _outputs: dict[int, Path]) -> dict:
            raise OSError("checkpoint failed")

        coordinator = self._coordinator(lambda: 0, publisher=fail)
        coordinator.record_segment_completion({"segment_no": 1, "output_wav": "one.wav"})

        with self.assertRaises(OSError):
            coordinator.flush()

        self.assertEqual(coordinator.pending_count, 1)
        self.assertEqual(coordinator.checkpointed_segment_nos, set())


class TtsCheckpointManifestTests(unittest.TestCase):
    def test_checkpoint_manifest_accumulates_published_segments(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache_dir = root / "cache"
            run_dir = root / "tts_jobs" / "run"
            run_dir.mkdir(parents=True)
            create_tts_manifest(
                cache_dir=cache_dir,
                run_dir=run_dir,
                book_id="book",
                job_id="job",
                selected=[{"segment_no": 1}, {"segment_no": 2}],
                generation_settings={},
                requested_worker_count=1,
                input_project_revision=1,
                input_fingerprint="fingerprint",
            )
            paths = SimpleNamespace(cache_dir=cache_dir, runtime_cache_dir=cache_dir)

            tts_run_service.record_tts_generation_checkpoint(
                paths=paths,
                job_id="job",
                segment_nos=[1],
                published_segments=["one.wav"],
            )
            manifest = tts_run_service.record_tts_generation_checkpoint(
                paths=paths,
                job_id="job",
                segment_nos=[2],
                published_segments=["two.wav"],
            )

        self.assertEqual(manifest["checkpointed_segment_nos"], [1, 2])
        self.assertEqual(manifest["completed_segment_nos"], [1, 2])
        self.assertEqual(manifest["checkpoint_count"], 2)
        self.assertEqual(manifest["published_segments"], ["one.wav", "two.wav"])
        self.assertIsNotNone(manifest["last_checkpoint_at"])

    def test_startup_recovery_preserves_abandoned_outputs(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_work_dir = root / "local" / "tts_jobs"
            run_dir = local_work_dir / "run"
            cache_dir = root / "project" / "cache"
            run_dir.mkdir(parents=True)
            create_tts_manifest(
                cache_dir=cache_dir,
                run_dir=run_dir,
                book_id="book",
                job_id="job",
                selected=[{"segment_no": 1}],
                generation_settings={},
                requested_worker_count=1,
                input_project_revision=1,
                input_fingerprint="fingerprint",
            )
            update_tts_manifest(
                cache_dir=cache_dir,
                job_id="job",
                status="running",
                checkpointed_segment_nos=[1],
            )

            with (
                patch.object(tts_runtime_service, "LOCAL_TTS_WORK_DIR", local_work_dir),
                patch.object(tts_runtime_service, "_process_is_alive", return_value=False),
            ):
                tts_runtime_service.reconcile_interrupted_tts_jobs()
            self.assertTrue(run_dir.exists())
            manifest = get_tts_manifest(cache_dir=cache_dir, job_id="job")

        self.assertIsNotNone(manifest)
        self.assertEqual(manifest["status"], "interrupted")
        self.assertFalse(manifest["run_dir_removed"])
        self.assertEqual(manifest["checkpointed_segment_nos"], [1])

    def test_stream_cleanup_marks_unfinished_manifest_interrupted(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache_dir = root / "cache"
            run_dir = root / "tts_jobs" / "run"
            run_dir.mkdir(parents=True)
            create_tts_manifest(
                cache_dir=cache_dir,
                run_dir=run_dir,
                book_id="book",
                job_id="job",
                selected=[{"segment_no": 1}],
                generation_settings={},
                requested_worker_count=1,
                input_project_revision=1,
                input_fingerprint="fingerprint",
            )
            update_tts_manifest(
                cache_dir=cache_dir,
                job_id="job",
                status="running",
                checkpointed_segment_nos=[1],
            )
            paths = SimpleNamespace(cache_dir=cache_dir, runtime_cache_dir=cache_dir)

            with (
                patch.object(
                    tts_run_service,
                    "get_book_paths",
                    return_value=paths,
                ),
                patch.object(
                    tts_run_service.TTS_JOB_REGISTRY,
                    "finish",
                ),
                patch.object(
                    tts_run_service,
                    "remove_tts_job_dir",
                    return_value=True,
                ),
            ):
                tts_run_service.finish_tts_generation_run(
                    book_id="book",
                    job_id="job",
                    run_dir=run_dir,
                )
            manifest = get_tts_manifest(cache_dir=cache_dir, job_id="job")
            run_manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))

        self.assertIsNotNone(manifest)
        self.assertEqual(manifest["status"], "interrupted")
        self.assertFalse(manifest["run_dir_removed"])
        self.assertEqual(run_manifest["job_id"], "job")
        self.assertEqual(run_manifest["book_id"], "book")
        self.assertNotIn("status", run_manifest)


class TtsCheckpointWiringTests(unittest.TestCase):
    def test_bulk_generation_publishes_checkpoint_before_terminal_finalize(self) -> None:
        selected = [
            {
                "segment_no": 1,
                "segment_uid": "seg-1",
                "content_kind": "text",
                "text_kind": "body",
                "text": "one",
                "tts_text": "one",
                "speaker": "narrator",
                "skip_tts": False,
            },
            {
                "segment_no": 2,
                "segment_uid": "seg-2",
                "content_kind": "text",
                "text_kind": "body",
                "text": "two",
                "tts_text": "two",
                "speaker": "narrator",
                "skip_tts": False,
            },
        ]
        voice_map = {
            "narrator": {
                "speaker_key": "narrator",
                "name": "Narrator",
                "ref_audio": "voice.wav",
            }
        }
        paths = SimpleNamespace(cache_dir=Path("cache"))
        run_dir = Path("run")
        cancel_flag_path = run_dir / "cancel.requested"

        def fake_worker_events(**kwargs):
            callback = kwargs["on_segment_complete"]
            callback({"segment_no": 1, "output_wav": "one.wav"})
            yield {"type": "progress", "current": 1, "total": 2, "segment_no": 1}
            callback({"segment_no": 2, "output_wav": "two.wav"})
            yield {"type": "progress", "current": 2, "total": 2, "segment_no": 2}
            return {
                "completed_segment_nos": [1, 2],
                "output_wavs_by_segment_no": {"1": "one.wav", "2": "two.wav"},
                "cancelled": False,
            }

        with (
            patch.object(tts_service, "acquire_project_operation", return_value=nullcontext()),
            patch.object(tts_service, "load_book"),
            patch.object(tts_service, "read_project_revision", return_value=1),
            patch.object(tts_service, "resolve_tts_rules", return_value=({"items": []}, {"items": [], "ruby": {"enabled": True, "corrections": []}})),
            patch.object(tts_service, "select_generation_items", return_value=selected),
            patch.object(tts_service, "_build_raw_voice_map", return_value=voice_map),
            patch.object(
                tts_service.TTS_JOB_REGISTRY,
                "create",
                return_value=SimpleNamespace(job_id="job"),
            ),
            patch.object(tts_service, "acquire_tts_generation_slot", return_value=True),
            patch.object(tts_service, "release_tts_generation_slot"),
            patch.object(
                tts_service,
                "start_tts_generation_run",
                return_value=SimpleNamespace(
                    paths=paths,
                    run_dir=run_dir,
                    cancel_flag_path=cancel_flag_path,
                ),
            ),
            patch.object(
                tts_service,
                "build_synthesis_worker_payload",
                return_value=({"payload": True}, "bf16"),
            ),
            patch.object(tts_service, "mark_tts_generation_run_running", return_value=1),
            patch.object(tts_service, "iter_tts_worker_events", side_effect=fake_worker_events),
            patch.object(
                tts_service,
                "_publish_tts_generation_checkpoint_if_current",
                return_value={"published_segments": ["one.wav", "two.wav"]},
            ) as checkpoint,
            patch.object(
                tts_service,
                "complete_tts_generation_run",
                return_value={"status": "generated"},
            ) as finalize,
            patch.object(tts_service, "finish_tts_generation_run"),
            patch.object(
                tts_service,
                "TtsCheckpointCoordinator",
                # Each clock read advances past the interval, so the second progress event flushes.
                side_effect=lambda **kwargs: TtsCheckpointCoordinator(clock=iter(range(0, 10**6, 100)).__next__, **kwargs),
            ),
        ):
            events = list(tts_service._generate_synthesis_events("book", segment_nos=[1, 2]))

        self.assertEqual(
            [event["type"] for event in events],
            ["job", "progress", "progress", "phase", "phase", "complete"],
        )
        self.assertEqual(
            [event.get("phase") for event in events if event["type"] == "phase"],
            [
                "checkpoint_publishing",
                "checkpoint_published",
            ],
        )
        checkpoint.assert_called_once()
        checkpoint_kwargs = checkpoint.call_args.kwargs
        self.assertEqual(
            [int(item["segment_no"]) for item in checkpoint_kwargs["checkpoint_selected"]],
            [1, 2],
        )
        self.assertEqual(
            checkpoint_kwargs["generated_outputs"],
            {1: Path("one.wav"), 2: Path("two.wav")},
        )
        finalize.assert_called_once()
        self.assertEqual(finalize.call_args.kwargs["coordinator"].checkpointed_segment_nos, {1, 2})

    def test_cancel_flushes_pending_segments(self) -> None:
        selected = [
            {
                "segment_no": segment_no,
                "segment_uid": f"seg-{segment_no}",
                "content_kind": "text",
                "text_kind": "body",
                "text": str(segment_no),
                "tts_text": str(segment_no),
                "speaker": "narrator",
                "skip_tts": False,
            }
            for segment_no in (1, 2)
        ]
        voice_map = {
            "narrator": {
                "speaker_key": "narrator",
                "name": "Narrator",
                "ref_audio": "voice.wav",
            }
        }
        paths = SimpleNamespace(cache_dir=Path("cache"), runtime_cache_dir=Path("cache"))
        run_dir = Path("run")

        def fake_worker_events(**kwargs):
            kwargs["on_segment_complete"]({"segment_no": 1, "output_wav": "one.wav"})
            yield {"type": "progress", "current": 1, "total": 2, "segment_no": 1}
            return {
                "completed_segment_nos": [1],
                "output_wavs_by_segment_no": {"1": "one.wav"},
                "cancelled": True,
            }

        with (
            patch.object(tts_service, "acquire_project_operation", return_value=nullcontext()),
            patch.object(tts_service, "load_book"),
            patch.object(tts_service, "read_project_revision", return_value=1),
            patch.object(tts_service, "resolve_tts_rules", return_value=({"items": []}, {"items": [], "ruby": {"enabled": True, "corrections": []}})),
            patch.object(tts_service, "select_generation_items", return_value=selected),
            patch.object(tts_service, "_build_raw_voice_map", return_value=voice_map),
            patch.object(
                tts_service.TTS_JOB_REGISTRY,
                "create",
                return_value=SimpleNamespace(job_id="job"),
            ),
            patch.object(tts_service, "acquire_tts_generation_slot", return_value=True),
            patch.object(tts_service, "release_tts_generation_slot"),
            patch.object(
                tts_service,
                "start_tts_generation_run",
                return_value=SimpleNamespace(
                    paths=paths,
                    run_dir=run_dir,
                    cancel_flag_path=run_dir / "cancel.requested",
                ),
            ),
            patch.object(
                tts_service,
                "build_synthesis_worker_payload",
                return_value=({"payload": True}, "bf16"),
            ),
            patch.object(tts_service, "mark_tts_generation_run_running", return_value=1),
            patch.object(tts_service, "iter_tts_worker_events", side_effect=fake_worker_events),
            patch.object(
                tts_service,
                "_publish_tts_generation_checkpoint_if_current",
                return_value={"published_segments": ["one.wav"]},
            ) as checkpoint,
            patch.object(
                tts_service,
                "complete_tts_generation_run",
                return_value={"status": "cancelled", "cancelled": True},
            ) as finalize,
            patch.object(tts_service, "finish_tts_generation_run"),
        ):
            events = list(tts_service._generate_synthesis_events("book", segment_nos=[1, 2]))

        self.assertEqual(
            [event.get("phase") for event in events if event["type"] == "phase"],
            ["cancel_checkpoint"],
        )
        checkpoint.assert_called_once()
        self.assertEqual(
            [item["segment_no"] for item in checkpoint.call_args.kwargs["checkpoint_selected"]],
            [1],
        )
        self.assertEqual(finalize.call_args.kwargs["coordinator"].checkpointed_segment_nos, {1})
        self.assertTrue(finalize.call_args.kwargs["cancelled"])
        self.assertEqual([e["type"] for e in events if e["type"] in {"complete", "error"}], ["complete"])
        complete_result = events[-1]["result"]
        self.assertTrue(complete_result["cancelled"])


class TtsGenerationCompletionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.selected = [
            {"segment_no": 1, "skip_tts": False},
            {"segment_no": 2, "skip_tts": True},
            {"segment_no": 3, "skip_tts": False},
        ]
        self.paths = SimpleNamespace(runtime_cache_dir=Path("cache"))

    def _coordinator(self, segment_nos: list[int]) -> TtsCheckpointCoordinator:
        coordinator = TtsCheckpointCoordinator(
            selected=self.selected,
            publisher=lambda selected, outputs: {"published_segments": [str(path) for path in outputs.values()]},
            time_interval_sec=120,
        )
        for segment_no in segment_nos:
            coordinator.record_segment_completion({"segment_no": segment_no, "output_wav": f"{segment_no}.wav"})
        coordinator.flush()
        return coordinator

    def _complete(self, coordinator: TtsCheckpointCoordinator, *, cancelled: bool) -> tuple[dict, dict]:
        with patch.object(tts_run_service, "update_tts_manifest") as manifest:
            result = tts_run_service.complete_tts_generation_run(
                book_id="book",
                paths=self.paths,
                job_id="job",
                selected=self.selected,
                coordinator=coordinator,
                worker_result={"completed_segment_nos": [1, 3], "captured_stdout_tail": "tail",
                               "output_dir": "temp", "output_wavs_by_segment_no": {"1": "temp/one.wav"}},
                cancelled=cancelled,
            )
        return result, manifest.call_args.kwargs

    def test_completed_run_summarizes_checkpointed_segments(self) -> None:
        result, manifest = self._complete(self._coordinator([3, 1, 2]), cancelled=False)

        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["segment_nos"], [1, 2, 3])
        self.assertEqual((result["skip_count"], result["synthesized_count"]), (1, 2))
        self.assertEqual(result["stdout_tail"], "tail")
        self.assertEqual(manifest["status"], "completed")
        self.assertEqual(manifest["final_segment_nos"], [1, 2, 3])
        self.assertEqual(manifest["schema_version"], 3)
        self.assertEqual(manifest["published_segments"], result["published_segments"])
        self.assertNotIn("published_segments", manifest["result"])
        self.assertNotIn("segment_nos", manifest["result"])
        self.assertNotIn("output_dir", manifest["worker_result"])
        self.assertNotIn("output_wavs_by_segment_no", manifest["worker_result"])
        self.assertNotIn("captured_stdout_tail", manifest["worker_result"])

    def test_cancelled_run_reports_only_published_segments(self) -> None:
        result, manifest = self._complete(self._coordinator([1]), cancelled=True)

        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["segment_nos"], [1])
        self.assertEqual(result["requested_count"], 3)
        self.assertEqual(manifest["status"], "cancelled")

    def test_uncancelled_run_with_unpublished_segment_fails_loudly(self) -> None:
        with self.assertRaises(RuntimeError):
            self._complete(self._coordinator([1, 2]), cancelled=False)


if __name__ == "__main__":
    unittest.main()
