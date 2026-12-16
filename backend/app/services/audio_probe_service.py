from __future__ import annotations

import os
import math
import shutil
import subprocess
import wave
from pathlib import Path

from fastapi import HTTPException
from ..ui_error import UiError
from ..utils.wav import read_wav_frames

from .tts_runtime_service import resolve_ffmpeg_shared_bin


FFMPEG_SHARED_BIN_ENV = "AI_AUDIOBOOK_FFMPEG_SHARED_BIN"


def _wav_duration_ms(path: Path) -> int | None:
    try:
        frames, frame_rate = read_wav_frames(path)
        return max(1, round(frames * 1000 / frame_rate))
    except (OSError, EOFError, wave.Error):
        return None


WINGET_PACKAGES_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"


def resolve_ffmpeg_tool(name: str) -> Path:
    """Find ffmpeg/ffprobe the same way for every caller; the backend PATH may lack winget installs."""
    executable = name + (".exe" if os.name == "nt" else "")
    configured_bin = os.environ.get(FFMPEG_SHARED_BIN_ENV, "").strip()
    if configured_bin and (Path(configured_bin) / executable).is_file():
        return (Path(configured_bin) / executable).resolve()

    on_path = shutil.which(name)
    if on_path:
        return Path(on_path).resolve()

    shared_bin = resolve_ffmpeg_shared_bin()
    if shared_bin is not None and (shared_bin / executable).is_file():
        return (shared_bin / executable).resolve()

    winget_builds = sorted(WINGET_PACKAGES_DIR.glob(f"*FFmpeg*/ffmpeg-*/bin/{executable}"), reverse=True)
    if winget_builds:
        return winget_builds[0].resolve()
    raise HTTPException(
        status_code=500,
        detail=(
            f"{name}를 찾을 수 없습니다. {FFMPEG_SHARED_BIN_ENV}, PATH, {WINGET_PACKAGES_DIR}를 확인했습니다. "
            f"FFmpeg를 설치하거나(winget install Gyan.FFmpeg) {FFMPEG_SHARED_BIN_ENV}에 bin 폴더를 지정하세요."
        ),
    )


def probe_audio_duration_ms(path: Path) -> int:
    resolved = path.resolve()
    if not resolved.is_file():
        raise UiError(400, f"Audio file not found: {resolved}", "errors.audioMissing", resolved)

    if resolved.suffix.lower() == ".wav":
        duration_ms = _wav_duration_ms(resolved)
        if duration_ms is not None:
            return duration_ms

    ffprobe = resolve_ffmpeg_tool("ffprobe")

    try:
        result = subprocess.run(
            [
                str(ffprobe),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(resolved),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UiError(400, f"Audio duration probe failed: {resolved}", "errors.probe", resolved) from exc

    if result.returncode != 0:
        detail = result.stderr.strip() or "unsupported or malformed audio"
        raise UiError(400, f"Audio decode validation failed: {resolved} ({detail})", "errors.decode", resolved, detail)
    try:
        duration_seconds = float(result.stdout.strip())
    except ValueError as exc:
        raise UiError(400, f"Invalid audio duration: {resolved}", "errors.invalidDuration", resolved) from exc
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise UiError(400, f"Audio has no usable duration: {resolved}", "errors.duration", resolved)
    return max(1, round(duration_seconds * 1000))
