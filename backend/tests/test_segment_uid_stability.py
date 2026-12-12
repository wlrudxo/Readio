from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


from app.routes import books as books_route
from app.services import generated_artifact_preservation_service as preservation_service
from app.services import project_snapshot_service
from app.services import segment_identity_service as identity_service
from app.services.segment_identity_service import build_segment_audio_filename, build_segment_uid
from app.services.segment_override_service import _apply_one_split_override
from app.services.segmentation_ruleset_service import (
    DEFAULT_SEGMENTATION_SETTINGS,
    build_segment_manifest,
    describe_segment_manifest_status,
    segment_override_signature,
)
from app.services.timeline_storage_service import write_timeline_file


def _segment(
    segment_no: int,
    *,
    sentence_index: int,
    text_start: int,
    text_end: int,
    text: str,
) -> dict:
    return {
               "chapter_uid": "chapter_0000",
        "schema_version": 2,
        "segment_no": segment_no,
        "content_kind": "text",
        "text": text,
        "source": {
            "path": "chapter.xhtml",
            "block_index": 1,
            "sentence_index": sentence_index,
            "text_start": text_start,
            "text_end": text_end,
        },
    }


def _uid_segment(*args, **kwargs) -> dict:
    item = _segment(*args, **kwargs)
    return {**item, "segment_uid": build_segment_uid(item)}


def _segments_after_first_is_split(old_segments: list[dict]) -> list[dict]:
    source_segments = [
        {
            "text": item["text"],
            "text_start": item["source"]["text_start"],
            "text_end": item["source"]["text_end"],
        }
        for item in old_segments
    ]
    split = _apply_one_split_override(
        source_segments,
        {
            "source": {
                "path": "chapter.xhtml",
                "block_index": 1,
                "text_start": 0,
                "text_end": 10,
            },
            "parts": ["First", "Part!"],
        },
    )
    candidates = [
        _segment(
            index,
            sentence_index=index,
            text_start=int(item["text_start"]),
            text_end=int(item["text_end"]),
            text=str(item["text"]),
        )
        for index, item in enumerate(split, start=1)
    ]
    return [{**item, "segment_uid": build_segment_uid(item)} for item in candidates]


class SegmentUidSchemeTests(unittest.TestCase):
    def test_v2_uid_does_not_depend_on_sentence_order(self) -> None:
        original = _segment(
            2,
            sentence_index=2,
            text_start=11,
            text_end=24,
            text="Later segment",
        )
        renumbered = {
            **original,
            "segment_no": 3,
            "source": {**original["source"], "sentence_index": 3},
        }

        self.assertEqual(build_segment_uid(original), build_segment_uid(renumbered))
        self.assertEqual(build_segment_uid(original), "seg_f260126a8b18")

    def test_override_signature_marks_manifest_stale_after_effective_edit(self) -> None:
        empty = {"schema_version": 1, "splits": []}
        original = {
            "schema_version": 1,
            "splits": [
                {
                    "source": {
                        "path": "chapter.xhtml",
                        "block_index": 1,
                        "text_start": 0,
                        "text_end": 10,
                    },
                    "parts": ["First", "Part!"],
                    "note": "metadata does not affect segmentation",
                }
            ],
        }
        edited = {
            **original,
            "splits": [{**original["splits"][0], "parts": ["FirstPart", "!"]}],
        }
        model = {"schema_version": 2, "spine": []}
        manifest = build_segment_manifest(
            segments=[], document_model=model, segment_overrides=original, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
        )

        status = describe_segment_manifest_status(
            manifest, document_model=model, segment_overrides=edited, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
        )
        self.assertEqual(status["status"], "stale")
        self.assertIn("segment_overrides", status["mismatches"])
        note_only = {**original, "splits": [{**original["splits"][0], "note": "changed"}]}
        self.assertEqual(
            describe_segment_manifest_status(
                manifest, document_model=model, segment_overrides=note_only, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
            )["status"],
            "current",
        )
        self.assertNotEqual(segment_override_signature(empty), segment_override_signature(original))

    def test_ruleset_version_difference_marks_manifest_stale(self) -> None:
        model = {"schema_version": 2, "spine": []}
        overrides = {"schema_version": 1, "splits": []}
        manifest = build_segment_manifest(
            segments=[], document_model=model, segment_overrides=overrides, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
        )
        manifest["segmentation_ruleset"] = {**manifest["segmentation_ruleset"], "version": "segmentation-rules-older"}

        status = describe_segment_manifest_status(
            manifest, document_model=model, segment_overrides=overrides, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
        )

        self.assertEqual(status["status"], "stale")
        self.assertEqual(status["mismatches"], ["version"])

    def test_segmentation_settings_change_marks_manifest_stale(self) -> None:
        model = {"schema_version": 2, "spine": []}
        overrides = {"schema_version": 1, "splits": []}
        manifest = build_segment_manifest(
            segments=[], document_model=model, segment_overrides=overrides, segmentation_settings=DEFAULT_SEGMENTATION_SETTINGS,
        )

        status = describe_segment_manifest_status(
            manifest, document_model=model, segment_overrides=overrides,
            segmentation_settings={"split_double_quotes": True},
        )

        self.assertEqual(status["mismatches"], ["segmentation_settings"])


class ViewerAssetBoundaryTests(unittest.TestCase):
    def test_static_viewer_asset_does_not_repeat_deep_segment_validation(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir).resolve()
            asset = root / "styles" / "book.css"
            asset.parent.mkdir()
            asset.write_text("body {}", encoding="utf-8")
            paths = SimpleNamespace(epub_contents_dir=root)

            with (
                patch.object(books_route.project_service, "get_book_paths", return_value=paths),
                patch.object(
                    project_snapshot_service,
                    "require_current_project_snapshot",
                ) as require_current,
                patch("app.services.reader_document_service.ensure_viewer_ready") as ensure_ready,
                patch("app.services.extract_service.ensure_epub_contents", return_value=root),
            ):
                response = books_route.get_book_viewer_file("book", "styles/book.css")

        require_current.assert_not_called()
        ensure_ready.assert_not_called()
        self.assertEqual(Path(response.path), asset)


class SegmentUidArtifactPreservationTests(unittest.TestCase):
    def test_split_keeps_unrelated_timeline_and_audio_mapping(self) -> None:
        old_segments = [
            _uid_segment(
                1,
                sentence_index=1,
                text_start=0,
                text_end=10,
                text="FirstPart!",
            ),
            _uid_segment(
                2,
                sentence_index=2,
                text_start=11,
                text_end=24,
                text="Later segment",
            ),
        ]
        next_segments = _segments_after_first_is_split(old_segments)
        removed_uid = old_segments[0]["segment_uid"]
        retained_uid = old_segments[1]["segment_uid"]

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            audio_segments_dir = root / "audio" / "segments"
            audio_segments_dir.mkdir(parents=True)
            timeline_json = root / "audio" / "timeline.json"
            paths = SimpleNamespace(
                audio_segments_dir=audio_segments_dir,
                timeline_json=timeline_json,
            )
            removed_audio = audio_segments_dir / build_segment_audio_filename(removed_uid, "narrator")
            retained_audio = audio_segments_dir / build_segment_audio_filename(retained_uid, "narrator")
            removed_audio.write_bytes(b"changed segment audio")
            variant = audio_segments_dir / build_segment_audio_filename(removed_uid, "old_speaker")
            similar = audio_segments_dir / f"{removed_uid}0_narrator.wav"
            variant.touch()
            similar.touch()
            retained_audio.write_bytes(b"unrelated segment audio")
            write_timeline_file(
                timeline_json,
                {
                    "items": [
                        {
                            "segment_no": 1,
                            "segment_uid": removed_uid,
                            "speaker_key_snapshot": "narrator",
                        },
                        {
                            "segment_no": 2,
                            "segment_uid": retained_uid,
                            "speaker_key_snapshot": "narrator",
                        },
                    ]
                },
            )
            labels = [
                {"segment_no": 1, "speaker": "narrator"},
                {"segment_no": 2, "speaker": "new_speaker"},
            ]

            with (
                patch.object(preservation_service, "get_book_paths", return_value=paths),
                patch.object(preservation_service, "read_speaker_labels", return_value=labels),
            ):
                plan = preservation_service.build_generated_artifact_preservation_plan(
                    "book",
                    old_segments=old_segments,
                    new_segments=next_segments,
                )
                deleted = preservation_service.cleanup_audio_segments_for_removed_uids(
                    "book", set(plan["stale_audio_uids"]))

            [timeline_item] = plan["timeline"]["items"]
            self.assertEqual(timeline_item["segment_no"], 3)
            self.assertEqual(timeline_item["segment_uid"], retained_uid)
            self.assertTrue(retained_audio.exists())
            self.assertFalse(removed_audio.exists())
            self.assertEqual(plan["result"]["timeline"], {"preserved_count": 1, "dropped_count": 1})
            self.assertEqual(timeline_item["speaker_key_snapshot"], "narrator")
            self.assertTrue(similar.exists())
            self.assertFalse(variant.exists())
            self.assertEqual(deleted["deleted_audio_files"], 2)


class SplitOffsetTests(unittest.TestCase):
    def test_split_part_offsets_follow_trimmed_text(self) -> None:
        text = "あっ！　と依頼人が言う。"
        split = _apply_one_split_override(
            [{"text": text, "text_start": 0, "text_end": len(text)}],
            {"source": {"path": "chapter.xhtml", "block_index": 1, "text_start": 0, "text_end": len(text)},
             "parts": ["あっ！", "　と依頼人が言う。"]},
        )
        self.assertEqual(split, [
            {"text": "あっ！", "text_start": 0, "text_end": 3},
            {"text": "と依頼人が言う。", "text_start": 4, "text_end": len(text)},
        ])
        for item in split:
            self.assertEqual(text[item["text_start"]:item["text_end"]], item["text"])


if __name__ == "__main__":
    unittest.main()
