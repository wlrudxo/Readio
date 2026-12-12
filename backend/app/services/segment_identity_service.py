from __future__ import annotations

import hashlib
import json
import re
from typing import Any


SEGMENT_AUDIO_FILENAME_RE = re.compile(r"^(seg_[0-9a-f]{12})_(.+)\.wav$", re.IGNORECASE)


def build_segment_uid(item: dict[str, Any]) -> str:
    """Stable ID from the segment's source range and text.

    ``sentence_index`` and ``segment_no`` are ordering data and are deliberately
    excluded: splitting an earlier sentence renumbers them without changing this
    segment's source range or text, so its audio and timeline stay attached.
    """
    source = item.get("source", item)
    payload = {
        "path": source.get("path") or "",
        "block_index": source.get("block_index"),
        "text_start": source.get("text_start"),
        "text_end": source.get("text_end"),
        "text": item.get("text") or "",
    }
    digest = hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return f"seg_{digest[:12]}"


def build_segment_audio_filename(segment_uid: str, speaker_key: str) -> str:
    return f"{segment_uid}_{speaker_key}.wav"


def segment_number(item: dict[str, Any]) -> int | None:
    raw = item.get("segment_no")
    if raw is None:
        return None
    return int(raw)
