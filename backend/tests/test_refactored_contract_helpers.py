from __future__ import annotations

import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.services.reader_dom_anchor_service import build_reader_body_html, count_reader_segment_anchors
from app.services import (
    document_v2_bootstrap_service,
    project_snapshot_service,
    reader_cache_service,
)
from app.utils.files import ArtifactReadError
from app.services.segment_status_service import resolve_segment_audio_state
from app.services.segment_status_service import (
    compute_change_reasons,
    compute_regen_state,
    resolve_generation_block_reason,
    resolve_status_descriptor,
)
from app.services.segment_status_service import compact_segment_status_item
from app.services.segment_status_service import compose_labeled_tts_segments, segment_label_key
from app.services.segmentation_ruleset_service import document_model_segment_signature
from app.services.tts_generation_settings_service import (
    is_generation_settings_changed,
    normalize_comparable_generation_settings,
    normalize_generation_settings_snapshot,
)
from app.utils.jsonl import emit_json_line
from app.services import tts_runtime_service
from app.services import generated_artifact_preservation_service as preservation_service


class FakeWorkerManager:
    def __init__(self, events: list[dict]) -> None:
        self.events = events
        self.calls: list[dict] = []

    def iter_synthesize_segments(self, **kwargs):
        self.calls.append(kwargs)
        yield from self.events


def drain_generator(generator):
    emitted = []
    while True:
        try:
            emitted.append(next(generator))
        except StopIteration as stop:
            return emitted, stop.value


class TtsGenerationSettingsTests(unittest.TestCase):
    def test_normalize_generation_settings_defaults_and_comparable_fields(self) -> None:
        snapshot = normalize_generation_settings_snapshot({"num_steps": "12", "truncation_factor": ""})

        self.assertEqual(snapshot["num_steps"], 12)
        self.assertEqual(snapshot["seed_base"], 424242)
        self.assertIsNone(snapshot["truncation_factor"])

        comparable = normalize_comparable_generation_settings({**snapshot, "seed_base": 999})
        self.assertNotIn("seed_base", comparable)
        self.assertEqual(comparable["num_steps"], 12)

    def test_generation_settings_changed_ignores_seed(self) -> None:
        timeline_item = {
            "generation_settings_snapshot": normalize_generation_settings_snapshot(
                {"num_steps": 20, "seed_base": 1}
            )
        }

        self.assertFalse(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"num_steps": 20, "seed_base": 2},
            )
        )
        self.assertTrue(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"num_steps": 21, "seed_base": 1},
            )
        )


class StreamingEventTests(unittest.TestCase):
    def test_emit_json_line_preserves_unicode_and_adds_newline(self) -> None:
        self.assertEqual(emit_json_line({"message": "안녕"}), '{"message": "안녕"}\n')


class TtsWorkerRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_manager = tts_runtime_service.PARALLEL_WORKER_MANAGER

    def tearDown(self) -> None:
        tts_runtime_service.PARALLEL_WORKER_MANAGER = self.original_manager

    def test_iter_worker_events_returns_result_without_emitting_worker_result(self) -> None:
        fake_manager = FakeWorkerManager(
            [
                {"type": "progress", "completed": 1},
                {"type": "worker_result", "result": {"output_wavs_by_segment_no": {"1": "a.wav"}}},
            ]
        )
        tts_runtime_service.PARALLEL_WORKER_MANAGER = fake_manager

        emitted, result = drain_generator(
            tts_runtime_service.iter_tts_worker_events(
                worker_count=2,
                base_payload={"job": "x"},
                items=[{"segment_no": 1}],
                cancel_flag_path=Path("cancel.requested"),
            )
        )

        self.assertEqual(emitted, [{"type": "progress", "completed": 1}])
        self.assertEqual(result, {"output_wavs_by_segment_no": {"1": "a.wav"}})
        self.assertEqual(fake_manager.calls[0]["worker_count"], 2)

    def test_iter_worker_events_raises_when_required_result_is_missing(self) -> None:
        tts_runtime_service.PARALLEL_WORKER_MANAGER = FakeWorkerManager([{"type": "progress"}])

        with self.assertRaises(HTTPException) as raised:
            drain_generator(
                tts_runtime_service.iter_tts_worker_events(
                    worker_count=1,
                    base_payload={},
                    items=[],
                    cancel_flag_path=Path("cancel.requested"),
                )
            )

        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(raised.exception.detail, "TTS worker completed without result")

    def test_iter_worker_events_forwards_completion_callback(self) -> None:
        fake_manager = FakeWorkerManager(
            [{"type": "worker_result", "result": {"ok": True}}]
        )
        tts_runtime_service.PARALLEL_WORKER_MANAGER = fake_manager
        callback = lambda _event: None

        drain_generator(
            tts_runtime_service.iter_tts_worker_events(
                worker_count=1,
                base_payload={},
                items=[{"segment_no": 1}],
                cancel_flag_path=Path("cancel.requested"),
                on_segment_complete=callback,
            )
        )

        self.assertIs(fake_manager.calls[0]["on_segment_complete"], callback)


class SegmentStatusTests(unittest.TestCase):
    def test_new_labeled_segment_needs_generation(self) -> None:
        stale, needs_regen = compute_regen_state(
            timeline_item={},
            speaker_key="narrator",
            ref_audio="voice.wav",
            voice_asset_fingerprint="fingerprint-a",
            tts_text="hello",
            skip_tts=False,
            generation_settings=None,
            has_segment_audio=False,
        )

        self.assertFalse(stale)
        self.assertTrue(needs_regen)
        self.assertIsNone(
            resolve_generation_block_reason(
                content_kind="text",
                speaker_key="narrator",
                ref_audio="voice.wav",
                voice_contract_error=None,
                skip_tts=False,
            )
        )

    def test_status_descriptor_and_change_reasons(self) -> None:
        timeline_item = {
            "speaker_key_snapshot": "old",
            "ref_audio_snapshot": "old.wav",
            "voice_snapshot": {"asset_fingerprint": "old-fingerprint"},
            "tts_text_snapshot": "hello",
            "skip_tts_snapshot": False,
            "pause_ms_snapshot": None,
        }

        reasons = compute_change_reasons(
            timeline_item=timeline_item,
            speaker_key="new",
            ref_audio="new.wav",
            voice_asset_fingerprint="new-fingerprint",
            tts_text="hello",
            skip_tts=False,
            generation_settings=None,
        )

        self.assertTrue(reasons["character_changed"])
        self.assertTrue(reasons["voice_changed"])
        self.assertTrue(reasons["voice_asset_changed"])
        self.assertFalse(reasons["tts_changed"])
        self.assertEqual(
            resolve_status_descriptor(
                has_timeline=True,
                speaker_key="new",
                skip_tts=False,
                stale=True,
                has_segment_audio=True,
                generation_settings_changed=False,
            )["status_category"],
            "needs_regen",
        )

    def test_compact_segment_status_item_keeps_true_state_and_drops_empty_values(self) -> None:
        compact = compact_segment_status_item(
            {
                "segment_no": 1,
                "segment_uid": "seg-1",
                "text": "hello",
                "generated": False,
                "stale": True,
                "needs_regen": False,
                "change_reasons": {"tts_changed": False},
                "status_category": "needs_regen",
                "metadata": {"private": True},
                "speaker": None,
            }
        )

        self.assertEqual(
            compact,
            {
                "segment_no": 1,
                "segment_uid": "seg-1",
                "text": "hello",
                "stale": True,
                "status_category": "needs_regen",
            },
        )


class SegmentLabelJoinTests(unittest.TestCase):
    def test_compose_labeled_tts_segments_keeps_contract_fields(self) -> None:
        segment = {
            "segment_no": 3,
            "segment_uid": "seg-3",
            "content_kind": "text",
            "text_kind": "body",
            "chapter_uid": "ch-1",
            "text": "hello",
            "path": "chapter.xhtml",
            "block_index": 1,
            "sentence_index": 0,
            "text_start": 2,
            "text_end": 7,
        }

        [merged] = compose_labeled_tts_segments([segment], {"3": "narrator"})

        self.assertEqual(segment_label_key(segment), "3")
        self.assertEqual(merged["segment_uid"], "seg-3")
        self.assertEqual(merged["speaker"], "narrator")
        self.assertEqual(merged["path"], "chapter.xhtml")


class ReaderCacheTests(unittest.TestCase):
    def test_unreadable_reader_cache_is_treated_as_rebuildable_derived_data(self) -> None:
        with self.assertLogs(reader_cache_service.logger, level="WARNING"):
            with (
                patch.object(
                    reader_cache_service,
                    "reader_document_cache_path",
                    return_value=Path("cache/viewer_document.json"),
                ),
                patch.object(
                    reader_cache_service,
                    "read_json",
                    side_effect=ArtifactReadError("bad cache"),
                ),
            ):
                self.assertIsNone(reader_cache_service.read_reader_cache("book", "viewer_document.json"))


class SegmentAudioStateTests(unittest.TestCase):
    def test_resolve_segment_audio_state_prefers_uid_speaker_artifact(self) -> None:
        with TemporaryDirectory() as temp_dir:
            audio_dir = Path(temp_dir)
            generated_audio = audio_dir / "seg-1_narrator.wav"
            generated_audio.write_bytes(b"wav")

            has_audio, audio_path = resolve_segment_audio_state(
                audio_dir,
                segment_uid="seg-1",
                speaker_key="narrator",
                timeline_item={"speaker_key_snapshot": "narrator", "audio_segment_path": str(audio_dir / "old.wav")},
            )

        self.assertTrue(has_audio)
        self.assertEqual(audio_path, str(generated_audio))


class GeneratedArtifactPreservationTests(unittest.TestCase):
    @staticmethod
    def _segment(segment_no: int, segment_uid: str, start: int, end: int) -> dict:
        return {
            "segment_no": segment_no,
            "segment_uid": segment_uid,
            "text": "0123456789"[start:end],
            "source": {
                "path": "chapter.xhtml",
                "block_index": 1,
                "text_start": start,
                "text_end": end,
            },
        }

    def test_remap_speaker_labels_inherits_when_old_segment_is_split(self) -> None:
        plan = preservation_service._build_remapped_speaker_labels_by_uid(
            [{"segment_no": 1, "speaker": "renako"}],
            [self._segment(1, "old-whole", 0, 10)],
            [self._segment(1, "new-head", 0, 5), self._segment(2, "new-tail", 5, 10)],
        )
        result = plan["result"]

        self.assertEqual(
            plan["items"],
            [
                {"segment_no": 1, "speaker": "renako"},
                {"segment_no": 2, "speaker": "renako"},
            ],
        )
        self.assertEqual(result["inherited_count"], 2)
        self.assertEqual(result["dropped_count"], 0)

    def test_only_unchanged_text_can_inherit_a_merged_label(self) -> None:
        labels = [{"segment_no": i, "speaker": "one"} for i in (1, 2)]
        old = [self._segment(1, "a", 0, 5), self._segment(2, "b", 5, 10)]
        merged = self._segment(1, "c", 0, 10)
        remap = preservation_service._build_remapped_speaker_labels_by_uid
        self.assertEqual(remap(labels, old, [merged])["items"], labels[:1])
        merged["text"] = "01234other"
        self.assertEqual(remap(labels, old, [merged])["items"], [])
        self.assertEqual(remap(labels[:1], [merged], old)["items"], [])

    def test_remap_speaker_labels_does_not_inherit_mixed_speaker_merge(self) -> None:
        plan = preservation_service._build_remapped_speaker_labels_by_uid(
            [{"segment_no": 1, "speaker": "renako"}, {"segment_no": 2, "speaker": "yoko"}],
            [self._segment(1, "old-head", 0, 5), self._segment(2, "old-tail", 5, 10)],
            [self._segment(1, "new-whole", 0, 10)],
        )
        result = plan["result"]

        self.assertEqual(plan["items"], [])
        self.assertEqual(result["inherited_count"], 0)
        self.assertEqual(result["dropped_count"], 2)


class ReaderDomAnchorTests(unittest.TestCase):
    def test_anchor_tracks_normalized_spaces_ruby_and_gaiji(self) -> None:
        for prefix, canonical in (
            ("　空   色", "空 色"),
            ("空 <em>  色</em>", "空 色"),
            ("<ruby>空<rt>そら</rt></ruby>　色", "空　色"),
            ('<img class="gaiji" alt="山" src="g.jpg"/>道', "山道"),
            ('<img class="gaiji" alt="富士" src="g.jpg"/>', "富士"),
            ("空&amp;amp;色", "空&色"),
        ):
            with self.subTest(prefix=prefix):
                html = build_reader_body_html(
                    f"<html><body><p>{prefix}「晴れた。」</p></body></html>",
                    segments_by_block_index={1: [
                        {"segment_no": 1, "text_start": 0},
                        {"segment_no": 2, "text_start": len(canonical)},
                    ]},
                )
                self.assertIn('data-reader-segment-no="2" aria-hidden="true"></span>「晴れた。」', html)
                self.assertEqual(count_reader_segment_anchors(html), 2)
                if prefix.startswith("<img"):
                    self.assertLess(html.index('data-reader-segment-no="1"'), html.index("<img"))

    def test_build_reader_body_html_inserts_segment_anchor(self) -> None:
        raw = "<html><body><p>  hello world</p></body></html>"
        body_html = build_reader_body_html(
            raw,
            segments_by_block_index={
                1: [
                    {
                        "segment_no": 7,
                        "segment_uid": "seg-7",
                        "text_start": 0,
                    }
                ]
            },
        )

        self.assertEqual(count_reader_segment_anchors(body_html), 1)
        self.assertIn('data-reader-segment-no="7"', body_html)
        self.assertIn('data-reader-segment-uid="seg-7"', body_html)


class SegmentationRulesetTests(unittest.TestCase):
    def test_document_model_segment_signature_changes_with_segment_text(self) -> None:
        base_model = {
            "schema_version": 2,
            "spine": [
                {
                    "path": "chapter.xhtml",
                    "role": "body",
                    "include_in_segments": True,
                    "blocks": [
                        {
                            "block_index": 1,
                            "content_kind": "text",
                            "text_kind": "body",
                            "text": "hello",
                        }
                    ],
                }
            ],
        }
        changed_model = {
            **base_model,
            "spine": [
                {
                    **base_model["spine"][0],
                    "blocks": [{**base_model["spine"][0]["blocks"][0], "text": "hello!"}],
                }
            ],
        }

        self.assertIsNotNone(document_model_segment_signature(base_model))
        self.assertNotEqual(
            document_model_segment_signature(base_model),
            document_model_segment_signature(changed_model),
        )


if __name__ == "__main__":
    unittest.main()
