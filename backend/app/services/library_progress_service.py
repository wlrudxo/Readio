"""Studio coverage and playback position on the same current text-segment axis.

Coverage has two layers: ``generated`` follows the shared timeline (Google Drive), so audio made on the
production PC counts everywhere; ``local`` is the part whose WAV exists on this PC and can play here.

Scanning every book's segments on each app start is slow, so the result is kept in a per-book sidecar
under the local runtime cache, keyed on the source artifacts' stat signatures and the saved position.
"""
import json
import logging
from collections import OrderedDict
from pathlib import Path
from threading import RLock

from . import listening_library_service as listening
from .project_service import get_book_paths, shelf_status, voice_counts
from .segment_status_service import list_segment_audio_filenames, resolve_segment_audio_state
from .timeline_storage_service import read_timeline_file
from ..utils.files import ArtifactReadError, read_json, write_json
from ..utils.jsonl import read_jsonl

SIDECAR_NAME = "studio_progress.json"
logger = logging.getLogger(__name__)

# Memory entries also hold the uid index, so a moved position does not rescan segments.
_cache: OrderedDict[str, dict] = OrderedDict()
MAX_INDEXED_BOOKS = 4
_cache_lock = RLock()


def _signature(path: Path) -> list[int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [stat.st_mtime_ns, stat.st_size]


def _add_to_ranges(ranges: list[dict], offset: int) -> None:
    if ranges and ranges[-1]["end"] == offset:
        ranges[-1]["end"] = offset + 1
    else:
        ranges.append({"start": offset, "end": offset + 1})


def _scan(paths, position: dict | None) -> tuple[dict, dict]:
    segments = sorted((item for item in read_jsonl(paths.segments_jsonl)
                       if item["text_kind"] != "scene_break"),
                      key=lambda item: item["segment_no"])
    timeline = {item["segment_uid"]: item for item in read_timeline_file(paths.timeline_json)["items"]}
    filenames = list_segment_audio_filenames(paths.audio_segments_dir)
    generated_ranges: list[dict] = []
    local_ranges: list[dict] = []
    index = {}
    for offset, segment in enumerate(segments):
        uid = segment["segment_uid"]
        generated = timeline.get(uid)
        if timeline or position:
            index[uid] = {"offset": offset, "segment_no": segment["segment_no"],
                          "duration_ms": generated["duration_ms"] if generated else 0}
        if generated is None:
            continue
        _add_to_ranges(generated_ranges, offset)
        has_audio, _ = resolve_segment_audio_state(paths.audio_segments_dir, segment_uid=uid,
            speaker_key=None, timeline_item=generated, audio_filenames=filenames)
        if has_audio:
            _add_to_ranges(local_ranges, offset)
    count = lambda ranges: sum(item["end"] - item["start"] for item in ranges)
    summary = {"segment_count": len(segments),
               "generated_count": count(generated_ranges), "generated_ranges": generated_ranges,
               "local_count": count(local_ranges), "local_ranges": local_ranges}
    return summary, index


def _position(summary: dict, index: dict, position: dict | None) -> dict:
    if position is None:
        return {"position_status": "none", "position_percent": None,
                "position_segment_no": None, "position_message": None}
    segment = index.get(position["segment_uid"])
    if segment is None:
        code = "library.unresolved"
        message = f"저장된 감상 위치가 현재 문장에 연결되지 않습니다: {position['segment_uid']}"
    elif not segment["duration_ms"]:
        code = "library.noDuration"
        message = f"저장된 문장의 음원 길이를 확인할 수 없습니다: {position['segment_uid']}"
    else:
        fraction = min(1, max(0, position["offset_ms"] / segment["duration_ms"]))
        return {"position_status": "resolved", "position_message": None,
                "position_segment_no": segment["segment_no"],
                "position_percent": (segment["offset"] + fraction) / summary["segment_count"] * 100}
    return {"position_status": "unresolved", "position_percent": None,
            "position_segment_no": None, "position_message": message,
            "position_ui": {"code": code, "params": [position["segment_uid"]]}}


def studio_progress_batch(book_ids: list[str]) -> dict[str, dict]:
    if not book_ids:
        return {}
    with listening.database() as db:
        rows = db.execute(f"""
            SELECT book_id, value FROM listening_records
            WHERE book_id IN ({','.join('?' for _ in book_ids)})
            AND kind='playback' AND record_id='position' AND deleted=0
        """, book_ids)
        positions = {row["book_id"]: json.loads(row["value"]) for row in rows}
    result = {}
    for book_id in book_ids:
        paths = get_book_paths(book_id)
        try:
            progress = _progress(paths, positions.get(book_id))
        except ArtifactReadError as exc:
            result[book_id] = {"progress_error": str(exc)}
            continue
        result[book_id] = {
            "studio_progress": progress, "status": shelf_status(paths),
            "library": voice_counts(progress["segment_count"], progress["generated_count"]),
        }
    return result


def get_studio_progress(book_id: str) -> dict:
    return _progress(get_book_paths(book_id), listening.get_record(book_id, "playback", "position"))


def _progress(paths, position: dict | None) -> dict:
    sources = (paths.segments_jsonl, paths.timeline_json, paths.audio_segments_dir)
    signature = [_signature(path) for path in sources]
    position_key = None if position is None else [position["segment_uid"], position["offset_ms"]]
    sidecar = paths.runtime_cache_dir / SIDECAR_NAME
    key = str(paths.project_dir)
    with _cache_lock:
        entry = _cache.get(key)
        if entry is not None and entry["signature"] != signature:
            del _cache[key]
            entry = None
        if entry is not None:
            _cache.move_to_end(key)
    if entry is None:
        try:
            entry = read_json(sidecar)
        except ArtifactReadError as exc:
            logger.warning("Ignoring unreadable progress cache %s: %s", sidecar, exc)
    if entry is not None and entry["signature"] != signature:
        entry = None
    if entry is not None and entry["position_key"] == position_key:
        return {**entry["summary"], **entry["position"]}

    if entry is not None and "index" in entry:
        summary, index = entry["summary"], entry["index"]
    else:
        summary, index = _scan(paths, position)
    entry = {"signature": signature, "summary": summary,
             "position_key": position_key, "position": _position(summary, index, position)}
    if [_signature(path) for path in sources] == signature:
        write_json(sidecar, entry)
        if index:
            with _cache_lock:
                _cache[key] = {**entry, "index": index}
                _cache.move_to_end(key)
                while len(_cache) > MAX_INDEXED_BOOKS:
                    _cache.popitem(last=False)
    return {**summary, **entry["position"]}
