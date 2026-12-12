from __future__ import annotations

import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app.services import project_service, tts_finalize_service
from app.services.segment_identity_service import build_segment_audio_filename
from app.utils.files import ArtifactReadError, read_json, write_json
from app.services.timeline_storage_service import write_timeline_file


def _write_wav(path: Path, sample: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(8_000)
        wav_file.writeframes(int(sample).to_bytes(2, "little", signed=True) * 80)


class TtsPublishTransactionTests(unittest.TestCase):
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
        # Exercise equivalent path spellings (also used by Windows 8.3 TEMP paths).
        alias_parent = Path(self.temp_dir.name) / "alias"
        alias_parent.mkdir()
        self.local_cache_patch = patch.object(
            project_service,
            "LOCAL_PROJECT_WORKSPACE_ROOT",
            alias_parent / ".." / "local-projects",
        )
        self.local_cache_patch.start()
        self.addCleanup(self.local_cache_patch.stop)

        self.paths = project_service.ensure_project_dirs("book")
        write_json(
            self.paths.book_json,
            {"id": "book", "title": "Book", "project_revision": 1},
        )
        self.selected = [
            {
                "segment_no": 1,
                "segment_uid": "seg_aaaaaaaaaaaa",
                "speaker": "narrator",
                "text": "Alpha",
                "tts_text": "Alpha",
                "skip_tts": False,
                "lead_in_ms": 0,
            },
            {
                "segment_no": 2,
                "segment_uid": "seg_bbbbbbbbbbbb",
                "speaker": "narrator",
                "text": "Beta",
                "tts_text": "Beta",
                "skip_tts": False,
                "lead_in_ms": 100,
            },
        ]
        self.final_paths = [
            self.paths.audio_segments_dir
            / build_segment_audio_filename(item["segment_uid"], item["speaker"])
            for item in self.selected
        ]
        for index, path in enumerate(self.final_paths, start=1):
            _write_wav(path, index)
        self.old_variant = (
            self.paths.audio_segments_dir
            / build_segment_audio_filename(self.selected[0]["segment_uid"], "old-speaker")
        )
        _write_wav(self.old_variant, 9)

        write_timeline_file(
            self.paths.timeline_json,
            {
                "items": [
                    {
                        "segment_no": int(item["segment_no"]),
                        "segment_uid": item["segment_uid"],
                        "tts_text_snapshot": f"old-{item['segment_no']}",
                    }
                    for item, final_path in zip(self.selected, self.final_paths)
                ]
            },
        )

        self.run_dir = Path(self.temp_dir.name) / "run"
        self.generated_outputs = {
            1: self.run_dir / "one.wav",
            2: self.run_dir / "two.wav",
        }
        _write_wav(self.generated_outputs[1], 101)
        _write_wav(self.generated_outputs[2], 102)

    def _canonical_snapshot(self) -> tuple[dict[str, bytes], bytes]:
        audio = {
            path.name: path.read_bytes()
            for path in self.paths.audio_segments_dir.glob("*.wav")
        }
        return audio, self.paths.timeline_json.read_bytes()

    def _finalize(self, generated_outputs: dict[int, Path] | None = None) -> dict:
        return tts_finalize_service.finalize_synthesis_run(
            "book",
            paths=self.paths,
            selected=self.selected,
            raw_voice_map={
                "narrator": {
                    "speaker_key": "narrator",
                    "name": "Narrator",
                    "ref_audio": None,
                }
            },
            generation_settings_snapshot={"num_steps": 20},
            generated_outputs=(
                self.generated_outputs if generated_outputs is None else generated_outputs
            ),
        )

    def _assert_transaction_cleaned(self) -> None:
        self.assertFalse(
            (self.paths.workspace_dir / "tts_publish_transactions").exists()
        )

    def test_publish_scans_once_and_only_replaces_selected_uid_variants(self) -> None:
        directory = self.paths.audio_segments_dir
        variant = directory / "seg_aaaaaaaaaaaa_old_speaker_2.wav"
        other = directory / "seg_aaaaaaaaaaab_old_speaker_2.wav"
        similar = directory / "seg_aaaaaaaaaaaa1_narrator.wav"
        for path in (variant, other, similar):
            _write_wav(path, 33)
        preserved = {p: p.read_bytes() for p in (other, similar, self.final_paths[1])}
        self.selected = self.selected[:1]
        with patch.object(tts_finalize_service.os, "scandir", wraps=tts_finalize_service.os.scandir) as scan:
            self._finalize()
        self.assertEqual(sum(call.args[0] == directory for call in scan.call_args_list), 1)
        self.assertFalse(self.old_variant.exists())
        self.assertFalse(variant.exists())
        self.assertEqual({p: p.read_bytes() for p in preserved}, preserved)

    def test_missing_worker_output_does_not_mutate_canonical_audio_or_timeline(self) -> None:
        before = self._canonical_snapshot()

        with self.assertRaises(HTTPException) as raised:
            self._finalize({1: self.generated_outputs[1]})

        self.assertEqual(raised.exception.detail["code"], "tts_worker_output_missing")
        self.assertEqual(self._canonical_snapshot(), before)
        self._assert_transaction_cleaned()

    def test_second_audio_replace_failure_rolls_back_first_audio_and_timeline(self) -> None:
        before = self._canonical_snapshot()
        real_replace = tts_finalize_service._replace_staged_file
        audio_replace_count = 0

        def fail_second_audio(staged: Path, target: Path) -> None:
            nonlocal audio_replace_count
            if target.suffix.lower() == ".wav":
                audio_replace_count += 1
                if audio_replace_count == 2:
                    raise OSError("second audio replace failed")
            real_replace(staged, target)

        with (
            patch.object(
                tts_finalize_service,
                "_replace_staged_file",
                side_effect=fail_second_audio,
            ),
            self.assertRaises(OSError),
        ):
            self._finalize()

        self.assertEqual(self._canonical_snapshot(), before)
        self._assert_transaction_cleaned()

    def test_timeline_replace_failure_restores_all_audio_and_timeline(self) -> None:
        before = self._canonical_snapshot()
        real_replace = tts_finalize_service._replace_staged_file

        def fail_timeline(staged: Path, target: Path) -> None:
            if target == self.paths.timeline_json:
                raise OSError("timeline replace failed")
            real_replace(staged, target)

        with (
            patch.object(
                tts_finalize_service,
                "_replace_staged_file",
                side_effect=fail_timeline,
            ),
            self.assertRaises(OSError),
        ):
            self._finalize()

        self.assertEqual(self._canonical_snapshot(), before)
        self._assert_transaction_cleaned()

    def test_first_local_publication_creates_missing_audio_directory(self) -> None:
        directory = self.paths.audio_segments_dir
        directory.rename(directory.with_name("other-pc"))
        self._finalize()
        for index, path in enumerate(self.final_paths, 1):
            self.assertEqual(path.read_bytes(), self.generated_outputs[index].read_bytes())

    def test_success_atomically_replaces_all_audio_and_timeline(self) -> None:
        result = self._finalize()

        self.assertEqual(self.final_paths[0].read_bytes(), self.generated_outputs[1].read_bytes())
        self.assertEqual(self.final_paths[1].read_bytes(), self.generated_outputs[2].read_bytes())
        self.assertFalse(self.old_variant.exists())
        timeline = read_json(self.paths.timeline_json)
        by_uid = {item["segment_uid"]: item for item in timeline["items"]}
        for item, final_path in zip(self.selected, self.final_paths):
            timeline_item = by_uid[item["segment_uid"]]
            self.assertEqual(timeline_item["tts_text_snapshot"], item["tts_text"])
            self.assertIn("generation_settings_snapshot_id", timeline_item)
            self.assertGreater(int(timeline_item["duration_ms"]), 0)
        self.assertEqual(result["published_segments"], [str(path.resolve()) for path in self.final_paths])
        self._assert_transaction_cleaned()


if __name__ == "__main__":
    unittest.main()
