from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import config
from app.services.tts_service import cleanup_old_tts_samples


class TtsSampleCacheTests(unittest.TestCase):
    def test_default_sample_cache_is_machine_local(self) -> None:
        with TemporaryDirectory() as temp_dir:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir}, clear=True):
                self.assertEqual(
                    config._resolve_local_tts_samples_dir(),
                    (Path(temp_dir) / "AI_AudioBookMaker" / "tts_samples").resolve(),
                )

    def test_default_voice_test_cache_is_machine_local(self) -> None:
        with TemporaryDirectory() as temp_dir:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir}, clear=True):
                self.assertEqual(
                    config._resolve_local_voice_test_runs_dir(),
                    (Path(temp_dir) / "AI_AudioBookMaker" / "voice_tests").resolve(),
                )

    def test_default_voice_source_sets_are_machine_local(self) -> None:
        with TemporaryDirectory() as temp_dir:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir}, clear=True):
                self.assertEqual(
                    config._resolve_local_voice_source_sets_dir(),
                    (Path(temp_dir) / "AI_AudioBookMaker" / "voice_sources").resolve(),
                )

    def test_local_runtime_falls_back_to_os_temp_not_project_data(self) -> None:
        with TemporaryDirectory() as temp_dir:
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(config.tempfile, "gettempdir", return_value=temp_dir),
            ):
                self.assertEqual(
                    config._resolve_local_voice_test_runs_dir(),
                    (Path(temp_dir) / "AI_AudioBookMaker" / "voice_tests").resolve(),
                )

    def test_cleanup_keeps_only_the_newest_sample_directories(self) -> None:
        with TemporaryDirectory() as temp_dir:
            samples_dir = Path(temp_dir)
            sample_dirs = [samples_dir / f"sample-{index}" for index in range(4)]
            for index, sample_dir in enumerate(sample_dirs):
                sample_dir.mkdir()
                (sample_dir / "sample.wav").write_bytes(b"audio")
                os.utime(sample_dir, (index, index))

            result = cleanup_old_tts_samples(samples_dir, keep=2)

            self.assertEqual(result, {"removed": 2, "failed": 0})
            self.assertEqual(
                {path.name for path in samples_dir.iterdir()},
                {"sample-2", "sample-3"},
            )


if __name__ == "__main__":
    unittest.main()
