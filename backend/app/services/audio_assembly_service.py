"""Assemble original segment WAVs and one authoritative sentence timeline."""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import ROOT_DIR
from .tts_audio_service import (
    DEFAULT_PARAGRAPH_BREAK_PAUSE_MS, DEFAULT_SAME_SPEAKER_PAUSE_MS,
    DEFAULT_SPEAKER_CHANGE_PAUSE_MS, _build_segment_audio_manifest, annotate_inter_segment_pauses,
)
from .audio_probe_service import resolve_ffmpeg_tool


def build_export_manifest(
    *,
    project_segments_dir: Path,
    items: list[dict[str, Any]],
    same_speaker_pause_ms: int = DEFAULT_SAME_SPEAKER_PAUSE_MS,
    paragraph_break_pause_ms: int = DEFAULT_PARAGRAPH_BREAK_PAUSE_MS,
    speaker_change_pause_ms: int = DEFAULT_SPEAKER_CHANGE_PAUSE_MS,
) -> dict[str, Any]:
    annotated_items = annotate_inter_segment_pauses(
        items,
        same_speaker_pause_ms=same_speaker_pause_ms,
        paragraph_break_pause_ms=paragraph_break_pause_ms,
        speaker_change_pause_ms=speaker_change_pause_ms,
    )
    return _build_segment_audio_manifest(
        project_segments_dir=project_segments_dir,
        items=annotated_items,
        missing_audio_status_code=400,
        missing_audio_detail_builder=lambda segment_no, segment_filename, _segment_path: (
            f"Export range has missing generated audio for segment {segment_no}: {segment_filename}"
        ),
    )


def write_export_wav(export_wav_path: Path, manifest_items: list[dict[str, Any]]) -> tuple[int, int]:
    first_audio = next((item["audio_file"] for item in manifest_items if not item["skip_tts"]), None)
    if first_audio is None:
        raise UiError(400, "No generated spoken audio found in the selected export range", "errors.noExportAudio")
    with wave.open(str(first_audio), "rb") as source:
        sample_rate = source.getframerate()
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
    written_frames = 0
    export_wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(export_wav_path), "wb") as output_wav:
        output_wav.setparams((channels, sample_width, sample_rate, 0, "NONE", "not compressed"))
        for item in manifest_items:
            gap_frames = item["start_frame"] - written_frames
            if gap_frames < 0:
                raise ValueError(f"Overlapping audio export frames for segment {item['segment_no']}")
            output_wav.writeframes(b"\x00" * gap_frames * channels * sample_width)
            if item["skip_tts"]:
                output_wav.writeframes(b"\x00" * item["frame_count"] * channels * sample_width)
            else:
                with wave.open(str(item["audio_file"]), "rb") as source:
                    if (source.getframerate(), source.getnchannels(), source.getsampwidth(), source.getnframes()) != (
                        sample_rate, channels, sample_width, item["frame_count"]
                    ):
                        raise HTTPException(status_code=500, detail=f"Audio export format/frame mismatch for segment {item['segment_no']}")
                    output_wav.writeframes(source.readframes(item["frame_count"]))
            written_frames = item["start_frame"] + item["frame_count"]
    return sample_rate, round(written_frames * 1000 / sample_rate)


def run_export_ffmpeg(args: list[str], *, error_message: str) -> None:
    command = [str(resolve_ffmpeg_tool("ffmpeg")), *args]
    result = subprocess.run(
        command,
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise HTTPException(
            status_code=500,
            detail={
                "message": error_message,
                "command": command,
                "stdout": result.stdout[-4000:],
                "stderr": result.stderr[-4000:],
            },
        )
