from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app.services import project_service, project_snapshot_service, reader_document_service
from app.services.document_v2_bootstrap_service import (
    bootstrap_document_v2,
    get_document_v2_status,
    preview_document_v2_rebuild,
)
from app.services.label_service import read_speaker_labels
from app.services.segment_identity_service import build_segment_audio_filename
from app.services.segment_override_service import _renumbering, add_segment_split_overrides, read_segment_overrides
from app.services.segment_repository import require_text_segments
from app.services.timeline_storage_service import read_timeline_file, write_timeline_file
from app.services.segmentation_ruleset_service import save_segmentation_settings
from app.utils.jsonl import read_jsonl, write_jsonl
from app.utils.files import ArtifactReadError, read_json, write_json


BACKEND_DIR = Path(__file__).resolve().parents[1]
PARAGRAPHS = [
    "朝が来た。",
    "行くぞ、と彼は言った。",
    "静かな町だった。",
    "待って、と彼女が叫んだ。",
    "夜になった。",
]


def _write_epub(path: Path, paragraphs: list[str] = PARAGRAPHS) -> None:
    body = "".join(f"<p>{text}</p>" for text in paragraphs)
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": (
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles>'
            '<rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
        ),
        "book.opf": (
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>分割</dc:title></metadata><manifest>'
            '<item id="c1" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            '</manifest><spine><itemref idref="c1"/></spine></package>'
        ),
        "nav.xhtml": (
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="toc"><ol><li><a href="chapter.xhtml">第一章</a></li></ol></nav></body></html>'
        ),
        "chapter.xhtml": (
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head>'
            f"<body>{body}</body></html>"
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)


class SegmentSplitBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        for name, value in (
            ("PROJECTS_DIR", self.root / "data" / "projects"),
            ("LOCAL_PROJECT_WORKSPACE_ROOT", self.root / "local" / "AI_AudioBookMaker" / "projects"),
        ):
            patcher = patch.object(project_service, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.paths = project_service.ensure_project_dirs("book")
        write_json(self.paths.book_json, {"id": "book", "title": "分割"})
        _write_epub(self.paths.epub)
        bootstrap_document_v2("book")
        self.segments = require_text_segments("book")
        self.assertEqual([item["text"] for item in self.segments], PARAGRAPHS)
        speakers = ["narrator", "hero", "narrator", "heroine", "narrator"]
        self.paths.speaker_labels_tsv.write_text(
            "segment_no\tspeaker\n" + "".join(f"{no}\t{speaker}\n" for no, speaker in enumerate(speakers, start=1)),
            encoding="utf-8",
        )
        write_timeline_file(self.paths.timeline_json, {"items": [
            {"segment_no": item["segment_no"], "segment_uid": item["segment_uid"], "speaker_key_snapshot": speaker}
            for item, speaker in zip(self.segments, speakers)
        ]})
        self.audio = {
            item["segment_uid"]: self.paths.audio_segments_dir / build_segment_audio_filename(item["segment_uid"], speaker)
            for item, speaker in zip(self.segments, speakers)
        }
        for audio in self.audio.values():
            audio.write_bytes(b"wav")

    def _uid(self, segment_no: int) -> str:
        return self.segments[segment_no - 1]["segment_uid"]

    def test_rebuild_rejects_legacy_and_unresolved_labels_without_writing(self) -> None:
        for labels in ("id\tspeaker\n1\thero\n", "segment_no\tspeaker\n99\thero\n"):
            self.paths.speaker_labels_tsv.write_text(labels, encoding="utf-8")
            before = {p: p.read_bytes() for p in (
                self.paths.speaker_labels_tsv, self.paths.timeline_json, self.paths.segments_jsonl, *self.audio.values(),
            )}
            with self.assertRaisesRegex(ArtifactReadError, "segment_no"):
                bootstrap_document_v2("book")
            self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_existing_labels_are_not_initial_labels_when_segments_disappear(self) -> None:
        self.paths.segments_jsonl.unlink()
        self.paths.timeline_json.unlink()
        for audio in self.audio.values():
            audio.unlink()
        before = self.paths.speaker_labels_tsv.read_bytes()
        with self.assertRaisesRegex(ArtifactReadError, "Segments are missing"):
            bootstrap_document_v2("book")
        self.assertEqual(self.paths.speaker_labels_tsv.read_bytes(), before)
        self.assertFalse(self.paths.segments_jsonl.exists())

    def test_batch_applies_every_split_in_one_rebuild_and_preserves_by_uid(self) -> None:
        revision = get_document_v2_status("book")["project_revision"]
        model_stat = self.paths.document_model_json.stat()
        events = []

        result = add_segment_split_overrides(
            "book",
            [  # Numbers from before the call, in any order.
                {"segment_no": 4, "parts": ["待って、", "と彼女が叫んだ。"]},
                {"segment_no": 2, "parts": ["行くぞ、", "と彼は言った。"]},
            ],
            on_event=events.append,
        )

        self.assertEqual(result["project_revision"], revision + 1)
        self.assertEqual(
            [(item["original_segment_no"], item["relabel_range"], [part["text"] for part in item["new_segments"]])
             for item in result["splits"]],
            [
                (2, {"start": 2, "end": 3}, ["行くぞ、", "と彼は言った。"]),
                (4, {"start": 5, "end": 6}, ["待って、", "と彼女が叫んだ。"]),
            ],
        )
        self.assertEqual(result["renumbering"], [
            {"old_start": 1, "old_end": 1, "shift": 0},
            {"old_start": 3, "old_end": 3, "shift": 1},
            {"old_start": 5, "old_end": 5, "shift": 2},
        ])
        self.assertEqual(events[0]["phase"], "validated")
        self.assertEqual(events[-1]["type"], "complete")

        # An immediate read sees the committed numbering, and unsplit segments keep their uid.
        segments = require_text_segments("book")
        self.assertEqual(
            [item["segment_uid"] for item in segments if item["segment_no"] in (1, 4, 7)],
            [self._uid(1), self._uid(3), self._uid(5)],
        )
        self.assertEqual(
            [(item["segment_no"], item["speaker"]) for item in read_speaker_labels("book")],
            [(1, "narrator"), (2, "hero"), (3, "hero"), (4, "narrator"), (5, "heroine"), (6, "heroine"), (7, "narrator")],
        )
        timeline = read_timeline_file(self.paths.timeline_json)["items"]
        self.assertEqual(
            [(item["segment_no"], item["segment_uid"]) for item in timeline],
            [(1, self._uid(1)), (4, self._uid(3)), (7, self._uid(5))],
        )
        self.assertEqual(
            {uid: audio.exists() for uid, audio in self.audio.items()},
            {self._uid(1): True, self._uid(2): False, self._uid(3): True, self._uid(4): False, self._uid(5): True},
        )

        # Only segment inputs changed: the document model is reused, and the result equals a full rebuild.
        self.assertEqual(self.paths.document_model_json.stat().st_mtime_ns, model_stat.st_mtime_ns)
        status = get_document_v2_status("book")
        self.assertTrue(status["snapshot_current"])
        self.assertTrue(status["reader_document_cache_fresh"])
        diff = preview_document_v2_rebuild("book")["diff"]
        self.assertEqual((diff["added_uid_count"], diff["removed_uid_count"], diff["renumbered_uid_count"]), (0, 0, 0))

    def test_rebuild_without_model_preserves_recorded_chapters_and_overrides(self) -> None:
        rows = read_jsonl(self.paths.segments_jsonl)
        rows[0]["tts_text_override"] = "custom"
        write_jsonl(self.paths.segments_jsonl, rows)
        self.paths.document_model_json.unlink()
        self.assertEqual(preview_document_v2_rebuild("book")["diff"]["removed_uid_count"], 0)
        bootstrap_document_v2("book")
        self.assertEqual(read_jsonl(self.paths.segments_jsonl), rows)
        self.assertEqual(self.audio[self._uid(1)].read_bytes(), b"wav")

    def test_missing_model_does_not_guess_legacy_chapter_identity(self) -> None:
        rows = read_jsonl(self.paths.segments_jsonl)
        rows[0]["chapter_uid"] = "ch_0001"
        write_jsonl(self.paths.segments_jsonl, rows)
        self.paths.document_model_json.unlink()
        with self.assertRaisesRegex(ArtifactReadError, "document_model.json.gz.*ch_0001"):
            bootstrap_document_v2("book")
        self.assertEqual(read_jsonl(self.paths.segments_jsonl), rows)
        self.paths.segments_jsonl.unlink()
        with self.assertRaisesRegex(ArtifactReadError, "segments.jsonl.gz"):
            bootstrap_document_v2("book")
        self.assertEqual(self.audio[self._uid(1)].read_bytes(), b"wav")

    def test_settings_change_and_short_segment_file_block_cached_viewer(self) -> None:
        reader_document_service.build_reader_document("book")
        save_segmentation_settings("book", {"split_double_quotes": True})
        self.assertEqual(get_document_v2_status("book")["problems"], ["segmentation_settings"])
        with self.assertRaises(HTTPException):
            reader_document_service.build_reader_document("book")
        bootstrap_document_v2("book")
        rows = read_jsonl(self.paths.segments_jsonl)
        rows[0]["tts_text_override"] = "custom"
        write_jsonl(self.paths.segments_jsonl, rows)
        self.assertTrue(get_document_v2_status("book")["snapshot_current"])
        write_jsonl(self.paths.segments_jsonl, rows[:-1])
        self.assertEqual(get_document_v2_status("book")["problems"], ["segment_count"])
        with self.assertRaises(HTTPException):
            reader_document_service.build_reader_document("book")

    def test_recopied_then_replaced_epub_blocks_reader_and_does_not_transfer_labels(self) -> None:
        epub = self.paths.epub
        stamp = epub.stat().st_mtime_ns
        os.utime(epub, ns=(stamp, stamp + 10_000_000))
        self.assertTrue(get_document_v2_status("book")["snapshot_current"])
        size = epub.stat().st_size
        _write_epub(epub, ["夜が来た。", *PARAGRAPHS[1:]])
        os.utime(epub, ns=(stamp, stamp + 20_000_000))
        self.assertEqual(epub.stat().st_size, size)
        self.assertEqual(get_document_v2_status("book")["problems"], ["epub_changed"])
        project_snapshot_service._snapshot_cache.clear()
        with self.assertRaises(HTTPException) as stale:
            reader_document_service.build_reader_document("book")
        self.assertEqual(stale.exception.status_code, 409)
        self.assertTrue(self.audio[self._uid(1)].exists())
        bootstrap_document_v2("book")
        self.assertEqual(require_text_segments("book")[0]["text"], "夜が来た。")
        self.assertEqual([row["segment_no"] for row in read_speaker_labels("book")], [2, 3, 4, 5])
        self.assertFalse(self.audio[self._uid(1)].exists())
        self.assertEqual(self.audio[self._uid(2)].read_bytes(), b"wav")

    def test_legacy_book_checks_text_without_rewriting_model(self) -> None:
        model = read_json(self.paths.document_model_json)
        del model["source"]["epub_sha256"]
        write_json(self.paths.document_model_json, model)
        before = self.paths.document_model_json.read_bytes()
        self.assertTrue(get_document_v2_status("book")["snapshot_current"])
        self.assertEqual(self.paths.document_model_json.read_bytes(), before)
        _write_epub(self.paths.epub, ["別の文章。", *PARAGRAPHS])
        self.assertEqual(get_document_v2_status("book")["problems"], ["epub_changed"])

    def test_removed_split_source_aborts_before_writing(self) -> None:
        add_segment_split_overrides("book", [{"segment_no": 5, "parts": ["夜に", "なった。"]}])
        before = self.paths.segment_overrides_json.read_bytes()
        _write_epub(self.paths.epub, PARAGRAPHS[:-1])
        with self.assertRaises(HTTPException) as missing:
            bootstrap_document_v2("book")
        self.assertEqual(missing.exception.detail["source"]["block_index"], 5)
        self.assertEqual(self.paths.segment_overrides_json.read_bytes(), before)

    def test_invalid_split_reports_every_error_and_writes_nothing(self) -> None:
        revision = get_document_v2_status("book")["project_revision"]
        overrides = self.paths.segment_overrides_json.read_bytes()

        with self.assertRaises(HTTPException) as caught:
            add_segment_split_overrides("book", [
                {"segment_no": 2, "parts": ["行くぞ、", "と彼は言った。"]},
                {"segment_no": 4, "parts": ["待って、", "と言った。"]},
                {"segment_no": 5, "parts": ["夜になった。"]},
                {"segment_no": 99, "parts": ["a", "b"]},
            ])

        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual([error["segment_no"] for error in caught.exception.detail["errors"]], [4, 5, 99])
        difference = caught.exception.detail["errors"][0]["first_difference"]
        self.assertIn("⟨here⟩", difference["context"])
        self.assertEqual(get_document_v2_status("book")["project_revision"], revision)
        self.assertEqual(self.paths.segment_overrides_json.read_bytes(), overrides)
        self.assertEqual(read_segment_overrides("book")["splits"], [])

    def test_split_list_shape_is_checked_before_anything_is_read(self) -> None:
        for splits in (
            [],
            [{"segment_no": 2, "parts": ["行くぞ、", "と彼は言った。"]}, {"segment_no": 2, "parts": ["a", "b"]}],
            [{"segment_no": "2", "parts": ["a", "b"]}],
            [{"segment_no": 2, "parts": ["a", 1]}],
            [{"segment_no": 2, "parts": ["a", "b"], "note": "x"}],
        ):
            with self.subTest(splits=splits), self.assertRaises(HTTPException) as caught:
                add_segment_split_overrides("book", splits)
            self.assertEqual(caught.exception.status_code, 400)

    def test_cli_single_and_batch_forms_print_committed_numbering(self) -> None:
        env = {
            **os.environ,
            "AI_AUDIOBOOK_DATA_DIR": str(self.root / "data"),
            "LOCALAPPDATA": str(self.root / "local"),
            "PYTHONIOENCODING": "utf-8",
        }

        def cli(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, str(BACKEND_DIR / "scripts" / "novel_text_cli.py"), "book", *args],
                input=stdin, env=env, capture_output=True, text=True, encoding="utf-8", check=True,
            )

        single = cli("segments", "split", "--segment-no", "2", "--stdin", stdin='["行くぞ、", "と彼は言った。"]')
        output = json.loads(single.stdout)
        self.assertEqual(output["status"], "committed")
        self.assertEqual(output["splits"][0]["relabel_range"], {"start": 2, "end": 3})
        self.assertIn("segments split:", single.stderr)
        self.assertEqual(cli("labels", "get", "--start", "1", "--end", "6").stdout,
                         "narrator 1 4 6\nhero 2-3\nheroine 5\n")

        splits_file = self.root / "splits.json"
        splits_file.write_text(json.dumps([{"segment_no": 5, "parts": ["待って、", "と彼女が叫んだ。"]}]), encoding="utf-8")
        batch = json.loads(cli("segments", "split", "--splits-file", str(splits_file)).stdout)
        self.assertEqual(batch["project_revision"], output["project_revision"] + 1)
        self.assertEqual(batch["renumbering"], [
            {"old_start": 1, "old_end": 4, "shift": 0},
            {"old_start": 6, "old_end": 6, "shift": 1},
        ])


class RenumberingTests(unittest.TestCase):
    def test_runs_group_old_numbers_by_shift_and_skip_split_originals(self) -> None:
        old = [{"segment_no": no, "segment_uid": f"u{no}"} for no in range(1, 7)]
        new = [{"segment_no": no, "segment_uid": uid} for no, uid in enumerate(
            ["u1", "a", "b", "u3", "u4", "c", "d", "e", "u6"], start=1)]
        self.assertEqual(_renumbering(old, new), [
            {"old_start": 1, "old_end": 1, "shift": 0},
            {"old_start": 3, "old_end": 4, "shift": 1},
            {"old_start": 6, "old_end": 6, "shift": 3},
        ])


if __name__ == "__main__":
    unittest.main()
