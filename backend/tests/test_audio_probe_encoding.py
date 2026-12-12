"""Exercise subprocess decoding without FFmpeg, audio, or a GPU."""
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import audio_probe_service, voice_test_service


@pytest.mark.parametrize("probe", ["audio", "voice"])
@pytest.mark.parametrize("returncode", [0, 1])
@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_probe_decodes_unicode_diagnostics_independent_of_windows_locale(
    tmp_path, monkeypatch, probe, returncode,
):
    media = tmp_path / "音声.mp3"
    media.write_bytes(b"fixture")
    original = media.read_bytes()
    diagnostic = "音声の形式を確認してください"
    run = subprocess.run
    # A short child emits exactly the bytes an external tool can return. Force
    # a legacy Windows default so this also covers UTF-8-enabled test machines.
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp949")

    def fake_ffprobe(command, **kwargs):
        return run([
            sys.executable, "-c",
            f"import sys; sys.stdout.buffer.write(b'1.25\\n'); "
            f"sys.stderr.buffer.write({diagnostic.encode('utf-8')!r}); sys.exit({returncode})",
        ], **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_ffprobe)
    monkeypatch.setattr(audio_probe_service, "resolve_ffmpeg_tool", lambda name: Path(name))
    monkeypatch.setattr(voice_test_service.shutil, "which", lambda name: name)
    if probe == "voice":
        assert voice_test_service._probe_audio_duration_sec(media) == (None if returncode else 1.25)
    elif returncode:
        with pytest.raises(HTTPException) as error:
            audio_probe_service.probe_audio_duration_ms(media)
        assert error.value.status_code == 400
        assert diagnostic in error.value.detail
    else:
        assert audio_probe_service.probe_audio_duration_ms(media) == 1250
    assert media.read_bytes() == original
