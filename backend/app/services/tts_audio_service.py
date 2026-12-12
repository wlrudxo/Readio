from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from ..utils.wav import read_wav_frames

from .segment_identity_service import build_segment_audio_filename, build_segment_uid
from .tts_generation_settings_service import (
    DEFAULT_SAME_SPEAKER_PAUSE_MS, DEFAULT_PARAGRAPH_BREAK_PAUSE_MS, DEFAULT_SPEAKER_CHANGE_PAUSE_MS,
)

IRODORI_SEGMENT_DURATION_LIMIT_MS = 30_000


def annotate_inter_segment_pauses(
    items: list[dict[str, Any]],
    *,
    same_speaker_pause_ms: int,
    paragraph_break_pause_ms: int,
    speaker_change_pause_ms: int,
) -> list[dict[str, Any]]:
    annotated: list[dict[str, Any]] = []
    previous_spoken_speaker: str | None = None

    for item in items:
        normalized = dict(item)
        if bool(normalized.get("skip_tts", False)):
            normalized["lead_in_ms"] = 0
            previous_spoken_speaker = None
            annotated.append(normalized)
            continue

        speaker = str(normalized.get("speaker") or "")
        lead_in_ms = 0
        if previous_spoken_speaker is not None:
            if (normalized.get("synthesis_group") and normalized["synthesis_group"] == annotated[-1].get("synthesis_group")
                    and normalized["segment_no"] == annotated[-1]["segment_no"] + 1):
                lead_in_ms = 0
            elif previous_spoken_speaker != speaker:
                lead_in_ms = int(speaker_change_pause_ms)
            elif _is_same_segment_block(annotated[-1], normalized):
                lead_in_ms = int(same_speaker_pause_ms)
            else:
                lead_in_ms = int(paragraph_break_pause_ms)
        normalized["lead_in_ms"] = lead_in_ms
        previous_spoken_speaker = speaker
        annotated.append(normalized)

    return annotated


def _is_same_segment_block(previous_item: dict[str, Any], current_item: dict[str, Any]) -> bool:
    previous_path = previous_item.get("path")
    current_path = current_item.get("path")
    previous_block = previous_item.get("block_index")
    current_block = current_item.get("block_index")
    if previous_path is None or current_path is None or previous_block is None or current_block is None:
        return True
    return str(previous_path) == str(current_path) and int(previous_block) == int(current_block)


def _format_srt_timestamp(ms: int) -> str:
    hours = ms // 3_600_000
    ms -= hours * 3_600_000
    minutes = ms // 60_000
    ms -= minutes * 60_000
    seconds = ms // 1_000
    ms -= seconds * 1_000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def _build_segment_audio_manifest(
    *,
    project_segments_dir: Path,
    items: list[dict[str, Any]],
    missing_audio_status_code: int,
    missing_audio_detail_builder: Callable[[int, str, Path], str] | None = None,
) -> dict[str, Any]:
    # Keep the assembly clock in WAV frames; round only displayed boundaries.
    audio: dict[int, tuple[Path, int]] = {}
    sample_rate = 0
    for item in items:
        if item.get("skip_tts", False):
            continue
        segment_no = int(item["segment_no"])
        uid = str(item.get("segment_uid") or build_segment_uid(item))
        filename = build_segment_audio_filename(uid, str(item["speaker"]))
        path = project_segments_dir / filename
        if not path.exists():
            detail = (missing_audio_detail_builder(segment_no, filename, path)
                      if missing_audio_detail_builder else f"Published segment file missing for segment {segment_no}: {path}")
            raise HTTPException(status_code=missing_audio_status_code, detail=detail)
        frames, rate = read_wav_frames(path)
        if sample_rate and sample_rate != rate:
            raise HTTPException(status_code=500, detail=f"Audio export format mismatch for segment {segment_no}")
        sample_rate = rate
        audio[segment_no] = (path, frames)
    sample_rate = sample_rate or 1000  # A silence-only timeline has no WAV clock.
    cursor_frames = 0
    previous_spoken_speaker: str | None = None
    manifest_items: list[dict[str, Any]] = []
    srt_entries: list[str] = []
    srt_index = 1

    for item in items:
        segment_no = int(item["segment_no"])
        segment_uid = str(item.get("segment_uid") or build_segment_uid(item))
        speaker = str(item["speaker"])
        text = str(item["text"])
        tts_text = str(item.get("tts_text") or "")
        skip_tts = bool(item.get("skip_tts", False))

        if skip_tts:
            pause_ms = int(item.get("pause_ms") or 0)
            frame_count = round(sample_rate * pause_ms / 1000)
            start_ms = round(cursor_frames * 1000 / sample_rate)
            end_ms = round((cursor_frames + frame_count) * 1000 / sample_rate)
            manifest_items.append(
                {
                    "segment_no": segment_no,
                    "segment_uid": segment_uid,
                    "speaker": speaker,
                    "text": text,
                    "tts_text": tts_text,
                    "audio_file": None,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "duration_ms": end_ms - start_ms,
                    "start_frame": cursor_frames,
                    "frame_count": frame_count,
                    "skip_tts": True,
                }
            )
            cursor_frames += frame_count
            previous_spoken_speaker = None
            continue

        segment_path, frame_count = audio[segment_no]

        has_explicit_lead_in = "lead_in_ms" in item
        lead_in_ms = int(item.get("lead_in_ms") or 0)
        if not has_explicit_lead_in and previous_spoken_speaker is not None:
            lead_in_ms = (
                DEFAULT_SAME_SPEAKER_PAUSE_MS
                if previous_spoken_speaker == speaker
                else DEFAULT_SPEAKER_CHANGE_PAUSE_MS
            )
        cursor_frames += round(sample_rate * lead_in_ms / 1000)

        start_ms = round(cursor_frames * 1000 / sample_rate)
        end_ms = round((cursor_frames + frame_count) * 1000 / sample_rate)
        manifest_items.append(
            {
                "segment_no": segment_no,
                "segment_uid": segment_uid,
                "speaker": speaker,
                "text": text,
                "tts_text": tts_text,
                "audio_file": str(segment_path),
                "start_ms": start_ms,
                "end_ms": end_ms,
                "duration_ms": end_ms - start_ms,
                "start_frame": cursor_frames,
                "frame_count": frame_count,
                "skip_tts": False,
            }
        )
        srt_entries.append(
            "\n".join(
                [
                    str(srt_index),
                    f"{_format_srt_timestamp(start_ms)} --> {_format_srt_timestamp(end_ms)}",
                    text,
                ]
            )
        )
        srt_index += 1
        cursor_frames += frame_count
        previous_spoken_speaker = speaker

    return {
        "items": manifest_items,
        "srt_text": "\n\n".join(srt_entries) + ("\n" if srt_entries else ""),
    }


def build_timeline_manifest(*, project_segments_dir: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
    return _build_segment_audio_manifest(
        project_segments_dir=project_segments_dir,
        items=items,
        missing_audio_status_code=500,
    )


def build_duration_warnings(manifest_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for item in manifest_items:
        duration_ms = int(item.get("duration_ms") or 0)
        segment_no = item.get("segment_no")
        if duration_ms <= IRODORI_SEGMENT_DURATION_LIMIT_MS or segment_no is None:
            continue
        warnings.append(
            {
                "type": "segment_duration_exceeded",
                "segment_no": int(segment_no),
                "duration_ms": duration_ms,
                "limit_ms": IRODORI_SEGMENT_DURATION_LIMIT_MS,
                "message": (
                    f"세그먼트 #{int(segment_no)} 길이 {duration_ms / 1000:.1f}초로 "
                    f"30초 제한을 초과했습니다."
                ),
            }
        )
    return warnings
