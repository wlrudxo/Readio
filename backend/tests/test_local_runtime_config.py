from __future__ import annotations

import os
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app import config
from app.services import audio_probe_service, project_service, tts_runtime_service


class RuntimeStorageContractTests(unittest.TestCase):
    def test_derived_caches_are_local_but_source_and_labels_stay_synced(self) -> None:
        paths = project_service.get_book_paths("Example Book")

        self.assertEqual(
            paths.runtime_cache_dir,
            config.LOCAL_PROJECT_WORKSPACE_ROOT / "example-book" / "cache",
        )
        self.assertEqual(paths.audio_segments_dir, paths.workspace_dir / "audio" / "segments")
        self.assertEqual(paths.viewer_document_cache_json, paths.runtime_cache_dir / "viewer_document.json.gz")
        self.assertEqual(paths.cover_thumbnail, paths.runtime_cache_dir / "cover_thumbnail.jpg")
        self.assertEqual(paths.document_model_json, paths.project_dir / "source" / "document_model.json.gz")
        self.assertEqual(paths.speaker_labels_tsv, paths.project_dir / "segments" / "speaker_labels.tsv")


class IrodoriLocalConfigTests(unittest.TestCase):
    def test_failed_config_write_preserves_original_bytes_and_other_settings(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            target = root / "local_config.json"
            original = {"data_dir": str(root / "old"), "irodori_tts_dir": str(root / "runtime")}
            target.write_text(json.dumps(original), encoding="utf-8")
            before = target.read_bytes()
            real_write = Path.write_text

            def interrupted(path, text, *args, **kwargs):
                real_write(path, text[:5], *args, **kwargs)
                raise OSError("disk write interrupted")

            with patch.object(config, "BACKEND_CONFIG_DIR", root), patch.object(config, "LOCAL_CONFIG_PATH", target):
                with patch.object(Path, "write_text", interrupted):
                    with self.assertRaisesRegex(OSError, "disk write interrupted"):
                        config.save_local_data_dir(root / "new")
                self.assertEqual(target.read_bytes(), before)
                self.assertEqual(list(root.glob("*.tmp")), [])
                config.save_local_data_dir(root / "new")
                stored = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(stored["data_dir"], str((root / "new").resolve()))
                self.assertEqual(stored["irodori_tts_dir"], original["irodori_tts_dir"])

    def test_missing_irodori_path_fails_explicitly(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(config, "_read_local_config", return_value={}),
        ):
            with self.assertRaisesRegex(RuntimeError, "Irodori-TTS path is not configured"):
                config.resolve_irodori_tts_dir()

    def test_relative_irodori_path_is_rejected(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(config, "_read_local_config", return_value={"irodori_tts_dir": "Irodori-TTS"}),
        ):
            with self.assertRaisesRegex(RuntimeError, "must be an absolute path"):
                config.resolve_irodori_tts_dir()

    def test_configured_irodori_root_requires_package_directory(self) -> None:
        with TemporaryDirectory() as temp_dir:
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(config, "_read_local_config", return_value={"irodori_tts_dir": temp_dir}),
            ):
                with self.assertRaisesRegex(RuntimeError, "missing package directory"):
                    config.resolve_irodori_tts_dir()

    def test_absolute_configured_irodori_root_is_resolved(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "irodori_tts").mkdir()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(config, "_read_local_config", return_value={"irodori_tts_dir": str(root)}),
            ):
                self.assertEqual(config.resolve_irodori_tts_dir(), root.resolve())


class IrodoriRuntimePythonTests(unittest.TestCase):
    def test_external_irodori_venv_is_the_only_runtime_candidate(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            python = root / ".venv" / "Scripts" / "python.exe"
            python.parent.mkdir(parents=True)
            python.touch()

            with patch.object(tts_runtime_service, "resolve_irodori_tts_dir", return_value=root):
                self.assertEqual(tts_runtime_service.resolve_irodori_python(), python)

    def test_missing_external_venv_never_falls_back_to_backend_venv(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            with (
                patch.object(tts_runtime_service, "resolve_irodori_tts_dir", return_value=root),
                self.assertRaises(HTTPException) as raised,
            ):
                tts_runtime_service.resolve_irodori_python()

            detail = str(raised.exception.detail)
            self.assertIn(str(root / ".venv" / "Scripts" / "python.exe"), detail)
            self.assertNotIn(str(config.ROOT_DIR / "backend" / ".venv"), detail)

    def test_subprocess_env_exposes_shared_ffmpeg_to_windows_worker(self) -> None:
        ffmpeg_bin = Path("C:/ffmpeg-shared/bin")
        with (
            patch.dict(os.environ, {"PATH": "C:/Windows/System32"}, clear=True),
            patch.object(tts_runtime_service, "resolve_ffmpeg_shared_bin", return_value=ffmpeg_bin),
        ):
            env = tts_runtime_service.build_subprocess_env()

        self.assertEqual(env[tts_runtime_service.FFMPEG_SHARED_BIN_ENV], str(ffmpeg_bin))
        self.assertEqual(env["PATH"].split(os.pathsep, 1)[0], str(ffmpeg_bin))

    def test_audio_probe_discovers_the_same_shared_ffmpeg_installation(self) -> None:
        with TemporaryDirectory() as temp_dir:
            ffmpeg_bin = Path(temp_dir)
            ffprobe = ffmpeg_bin / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
            ffprobe.touch()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(audio_probe_service.shutil, "which", return_value=None),
                patch.object(audio_probe_service, "resolve_ffmpeg_shared_bin", return_value=ffmpeg_bin),
            ):
                self.assertEqual(audio_probe_service.resolve_ffmpeg_tool("ffprobe"), ffprobe.resolve())

    def test_ffmpeg_tool_falls_back_to_winget_full_build_then_fails_explicitly(self) -> None:
        with TemporaryDirectory() as temp_dir:
            packages = Path(temp_dir)
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(audio_probe_service.shutil, "which", return_value=None),
                patch.object(audio_probe_service, "resolve_ffmpeg_shared_bin", return_value=None),
                patch.object(audio_probe_service, "WINGET_PACKAGES_DIR", packages),
            ):
                with self.assertRaises(HTTPException) as raised:
                    audio_probe_service.resolve_ffmpeg_tool("ffmpeg")
                self.assertIn("ffmpeg를 찾을 수 없습니다", str(raised.exception.detail))

                ffmpeg_bin = packages / "Gyan.FFmpeg_Microsoft.Winget.Source" / "ffmpeg-7.1.1-full_build" / "bin"
                ffmpeg_bin.mkdir(parents=True)
                ffmpeg = ffmpeg_bin / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
                ffmpeg.touch()
                self.assertEqual(audio_probe_service.resolve_ffmpeg_tool("ffmpeg"), ffmpeg.resolve())


if __name__ == "__main__":
    unittest.main()
