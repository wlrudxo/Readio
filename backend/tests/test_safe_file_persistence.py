from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app.services import label_service, timeline_service
from app.main import artifact_read_error_handler
from app.utils.files import ArtifactReadError, read_json
from app.utils.jsonl import read_jsonl, write_jsonl


class JsonArtifactReadTests(unittest.TestCase):
    def test_missing_json_uses_requested_default(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "optional.json"
            default = {"items": []}

            self.assertIs(read_json(path, default=default), default)

    def test_existing_empty_or_malformed_json_fails_closed(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "artifact.json"
            for content in ("", '{"items":'):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(ArtifactReadError, str(path).replace("\\", "\\\\")):
                        read_json(path, default={"items": []})

    def test_existing_unreadable_json_fails_closed(self) -> None:
        path = Path("unreadable.json")
        with patch.object(Path, "read_text", side_effect=PermissionError("access denied")):
            with self.assertRaisesRegex(ArtifactReadError, "unreadable.json") as raised:
                read_json(path, default={})

        self.assertIsInstance(raised.exception.__cause__, PermissionError)

    def test_artifact_read_error_has_an_actionable_http_boundary(self) -> None:
        response = asyncio.run(
            artifact_read_error_handler(
                None,  # type: ignore[arg-type]
                ArtifactReadError("Malformed JSON artifact at C:\\data\\timeline.json"),
            )
        )

        self.assertEqual(response.status_code, 409)
        payload = json.loads(response.body)
        self.assertEqual(payload["detail"]["code"], "project_artifact_unreadable")
        self.assertIn("C:\\data\\timeline.json", payload["detail"]["message"])
        self.assertTrue(payload["detail"]["action"])


class JsonlArtifactTests(unittest.TestCase):
    def test_missing_and_empty_jsonl_represent_no_records(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "segments.jsonl"
            self.assertEqual(read_jsonl(path), [])

            path.write_text("", encoding="utf-8")
            self.assertEqual(read_jsonl(path), [])

    def test_malformed_jsonl_reports_path_and_record_line(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "segments.jsonl"
            path.write_text('{"segment_no": 1}\n{"segment_no":\n', encoding="utf-8")

            with self.assertRaises(ArtifactReadError) as raised:
                read_jsonl(path)

            message = str(raised.exception)
            self.assertIn(str(path), message)
            self.assertIn("line 2", message)

    def test_jsonl_atomic_replace_failure_preserves_existing_file_and_cleans_temp(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "segments.jsonl"
            original = '{"segment_no": 1}\n'
            path.write_text(original, encoding="utf-8")

            with patch.object(Path, "replace", side_effect=OSError("replace failed")):
                with self.assertRaisesRegex(OSError, "replace failed"):
                    write_jsonl(path, [{"segment_no": 2}])

            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(list(path.parent.glob(f"{path.name}.*.tmp")), [])

    def test_jsonl_atomic_write_replaces_content_without_leaving_temp(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "segments.jsonl"

            write_jsonl(path, [{"segment_no": 1, "text": "안녕"}])

            self.assertEqual(read_jsonl(path), [{"segment_no": 1, "text": "안녕"}])
            self.assertEqual(list(path.parent.glob(f"{path.name}.*.tmp")), [])


class SpeakerLabelPersistenceTests(unittest.TestCase):
    @staticmethod
    def _book_paths(path: Path) -> SimpleNamespace:
        return SimpleNamespace(speaker_labels_tsv=path)

    def test_missing_speaker_labels_remain_optional(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "speaker_labels.tsv"
            with (
                patch.object(label_service, "load_book"),
                patch.object(label_service, "get_book_paths", return_value=self._book_paths(path)),
            ):
                self.assertEqual(label_service.read_speaker_labels("book"), [])

    def test_utf8_bom_speaker_labels_are_read_without_rewriting_source(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "speaker_labels.tsv"
            path.write_text("segment_no\tspeaker\n1\t나레이터\n", encoding="utf-8-sig")
            original = path.read_bytes()
            with (
                patch.object(label_service, "load_book"),
                patch.object(label_service, "get_book_paths", return_value=self._book_paths(path)),
            ):
                self.assertEqual(label_service.read_speaker_labels("book"), [{"segment_no": 1, "speaker": "나레이터"}])
            self.assertEqual(path.read_bytes(), original)

    def test_corrupt_speaker_labels_are_not_overwritten_by_merge(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "speaker_labels.tsv"
            original = "segment_no\tspeaker\nnot-a-number\tnarrator\n"
            path.write_text(original, encoding="utf-8")

            with (
                patch.object(label_service, "load_book"),
                patch.object(label_service, "get_book_paths", return_value=self._book_paths(path)),
            ):
                with self.assertRaisesRegex(ArtifactReadError, "invalid segment_no"):
                    label_service.apply_speaker_labels(
                        "book",
                        [{"segment_no": 2, "speaker": "narrator"}],
                        validate=False,
                    )

            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_speaker_label_atomic_replace_failure_preserves_existing_file_and_cleans_temp(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "speaker_labels.tsv"
            original = "segment_no\tspeaker\n1\tnarrator\n"
            path.write_text(original, encoding="utf-8")

            with (
                patch.object(label_service, "load_book"),
                patch.object(label_service, "get_book_paths", return_value=self._book_paths(path)),
                patch.object(Path, "replace", side_effect=OSError("replace failed")),
            ):
                with self.assertRaisesRegex(OSError, "replace failed"):
                    label_service.write_speaker_labels(
                        "book",
                        [{"segment_no": 2, "speaker": "hero"}],
                    )

            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(list(path.parent.glob(f"{path.name}.*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
