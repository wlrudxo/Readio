from __future__ import annotations

import os
from pathlib import Path


FFMPEG_SHARED_BIN_ENV = "AI_AUDIOBOOK_FFMPEG_SHARED_BIN"
_FFMPEG_DLL_DIRECTORY_HANDLE = None


def register_ffmpeg_dll_directory() -> None:
    """Register the resolved shared FFmpeg directory for Windows DLL loading."""
    global _FFMPEG_DLL_DIRECTORY_HANDLE
    if os.name != "nt" or _FFMPEG_DLL_DIRECTORY_HANDLE is not None:
        return

    raw_path = os.environ.get(FFMPEG_SHARED_BIN_ENV, "").strip()
    if not raw_path:
        return

    ffmpeg_bin = Path(raw_path)
    if not ffmpeg_bin.is_absolute() or not ffmpeg_bin.is_dir():
        raise RuntimeError(
            f"{FFMPEG_SHARED_BIN_ENV} must point to an existing absolute directory: {raw_path}"
        )
    _FFMPEG_DLL_DIRECTORY_HANDLE = os.add_dll_directory(str(ffmpeg_bin))
