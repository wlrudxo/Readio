from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import threading
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import PROJECTS_DIR, USER_DATA_DIR
from ..utils.files import ArtifactReadError, read_json, write_json
from .audio_probe_service import probe_audio_duration_ms
from .project_state_service import acquire_project_operation

ALLOWED_REFERENCE_VOICE_SUFFIXES = {".wav", ".ogg", ".mp3", ".ogx"}
MANAGED_VOICE_PREFIX = "voice:"
VOICE_LIBRARY_SCHEMA_VERSION = 3
REFERENCE_TARGET_SECONDS = 120.0
VOICE_LIBRARY_DIR = USER_DATA_DIR / "voices"
VOICE_LIBRARY_PATH = VOICE_LIBRARY_DIR / "voice_library.json"

# One backend process serves concurrent requests. When both are needed, acquire
# project locks (sorted book IDs) first, then this reentrant library lock.
_VOICE_LIBRARY_LOCK = threading.RLock()


@contextmanager
def _voice_library_operation():
    with _VOICE_LIBRARY_LOCK:
        yield

VOICE_GENDERS = {"female", "male", "other", "unknown"}
_GENDER_ALIASES = {
    "female": "female",
    "여성": "female",
    "male": "male",
    "남성": "male",
    "other": "other",
    "기타": "other",
    "unknown": "unknown",
    "미지정": "unknown",
}
_WORK_ALIASES = {
    "무리무리": "무리무리",
    "원신": "원신",
    "명일방주": "명일방주",
    "붕괴:스타레일": "붕괴: 스타레일",
    "붕괴: 스타레일": "붕괴: 스타레일",
    "블아": "블루 아카이브",
    "블루 아카이브": "블루 아카이브",
}
_VOICE_TAG_ALIASES = {
    "절제됨": "감정 절제",
}


def _stored_suffix(suffix: str) -> str:
    return ".ogg" if suffix.lower() == ".ogx" else suffix.lower()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify_voice_id(value: str) -> str:
    normalized = str(value or "").strip().lower()
    normalized = re.sub(r"[^a-z0-9가-힣ぁ-んァ-ヶ一-龯_-]+", "-", normalized)
    normalized = re.sub(r"-+", "-", normalized).strip("-_")
    return normalized or "voice"


def _normalize_tags(value: Any) -> list[str]:
    if value is None:
        return []
    raw_items = value if isinstance(value, list) else [value]
    tags: list[str] = []
    seen: set[str] = set()
    for raw_item in raw_items:
        for item in re.split(r"[,;\n]+", str(raw_item or "")):
            tag = item.strip()
            if not tag:
                continue
            key = tag.casefold()
            if key in seen:
                continue
            seen.add(key)
            tags.append(tag)
    return tags


def _normalize_work(value: Any) -> str:
    raw = str(value or "").strip()
    return _WORK_ALIASES.get(raw.casefold(), raw)


def _normalize_gender(value: Any, *, status_code: int = 500) -> str:
    raw = str(value or "unknown").strip().casefold() or "unknown"
    gender = _GENDER_ALIASES.get(raw)
    if gender is None or gender not in VOICE_GENDERS:
        raise HTTPException(status_code=status_code, detail=f"Unsupported voice gender: {value}")
    return gender


def _normalize_voice_tags(value: Any, *, work: str, gender: str) -> list[str]:
    normalized_work = _normalize_work(work)
    tags: list[str] = []
    seen: set[str] = set()
    for tag in _normalize_tags(value):
        tag_key = tag.casefold()
        if tag_key in _GENDER_ALIASES:
            continue
        if normalized_work and _normalize_work(tag).casefold() == normalized_work.casefold():
            continue
        normalized_tag = _VOICE_TAG_ALIASES.get(tag_key, tag)
        normalized_key = normalized_tag.casefold()
        if normalized_key in seen:
            continue
        seen.add(normalized_key)
        tags.append(normalized_tag)
    return tags


def _managed_ref_audio(voice_key: str) -> str:
    return f"{MANAGED_VOICE_PREFIX}{voice_key}"


def _managed_file_path(relative_path: str) -> Path:
    base_dir = VOICE_LIBRARY_DIR.resolve()
    resolved = (base_dir / relative_path).resolve()
    if resolved != base_dir and base_dir not in resolved.parents:
        raise HTTPException(status_code=400, detail="Invalid managed voice path")
    return resolved


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _asset_fingerprint(clips: Iterable[dict[str, Any]]) -> str:
    active = [
        {
            "clip_uid": str(clip.get("clip_uid") or ""),
            "content_sha256": str(clip.get("content_sha256") or ""),
            "order": index,
        }
        for index, clip in enumerate(_ordered_clips(clips))
        if clip.get("enabled") is not False
    ]
    serialized = json.dumps(active, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _ordered_clips(clips: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = [clip for clip in clips if isinstance(clip, dict)]
    return sorted(
        normalized,
        key=lambda clip: (
            int(clip.get("order") or 0),
            str(clip.get("original_filename") or "").casefold(),
            str(clip.get("clip_uid") or ""),
        ),
    )


def _normalize_clip(raw: dict[str, Any], *, order: int) -> dict[str, Any]:
    clip_uid = str(raw.get("clip_uid") or "").strip()
    relative_path = str(raw.get("path") or "").strip()
    if not clip_uid or not relative_path:
        raise HTTPException(status_code=500, detail="Voice library clip contract is invalid")
    duration_ms = raw.get("duration_ms")
    return {
        "clip_uid": clip_uid,
        "path": relative_path,
        "original_filename": str(raw.get("original_filename") or Path(relative_path).name),
        "source_relative_path": str(raw.get("source_relative_path") or ""),
        "content_sha256": str(raw.get("content_sha256") or ""),
        "duration_ms": int(duration_ms) if duration_ms is not None else None,
        "order": order,
        "enabled": raw.get("enabled") is not False,
        "transcript": str(raw.get("transcript") or "").strip() or None,
        "style_tags": _normalize_tags(raw.get("style_tags")),
        "created_at": raw.get("created_at") or _now_iso(),
    }


def _normalize_asset(raw: dict[str, Any]) -> dict[str, Any]:
    voice_key = _slugify_voice_id(str(raw.get("voice_key") or ""))
    work = _normalize_work(raw.get("work"))
    gender = _normalize_gender(raw.get("gender"))
    clips = [
        _normalize_clip(clip, order=index)
        for index, clip in enumerate(_ordered_clips(raw.get("clips") or []))
    ]
    return {
        "voice_key": voice_key,
        "display_name": str(raw.get("display_name") or "").strip() or voice_key,
        "notes": str(raw.get("notes") or "").strip(),
        "work": work,
        "gender": gender,
        "tags": _normalize_voice_tags(raw.get("tags"), work=work, gender=gender),
        "enabled": raw.get("enabled") is not False,
        "asset_revision": max(1, int(raw.get("asset_revision") or 1)),
        "asset_fingerprint": _asset_fingerprint(clips),
        "clips": clips,
        "created_at": raw.get("created_at") or _now_iso(),
        "updated_at": raw.get("updated_at") or _now_iso(),
    }


@_voice_library_operation()
def _save_voice_library(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "schema_version": VOICE_LIBRARY_SCHEMA_VERSION,
        "items": [
            _normalize_asset(item)
            for item in payload.get("items", [])
            if isinstance(item, dict) and str(item.get("voice_key") or "").strip()
        ],
    }
    write_json(VOICE_LIBRARY_PATH, normalized)
    # Refresh the snapshot from what was written: a same-size rewrite (e.g. reordered clips)
    # can keep the stat signature when writes land within the filesystem's timestamp step.
    global _voice_library_cache
    stat = VOICE_LIBRARY_PATH.stat()
    _voice_library_cache = ((str(VOICE_LIBRARY_PATH), stat.st_mtime_ns, stat.st_size), copy.deepcopy(normalized))
    return normalized


_voice_library_cache: tuple[tuple[str, int, int], dict[str, Any]] | None = None


@_voice_library_operation()
def _voice_library_snapshot() -> dict[str, Any]:
    """Read-only normalized library, reused while the manifest's stat signature is unchanged."""
    global _voice_library_cache
    try:
        stat = VOICE_LIBRARY_PATH.stat()
    except FileNotFoundError:
        return {"schema_version": VOICE_LIBRARY_SCHEMA_VERSION, "items": []}
    signature = (str(VOICE_LIBRARY_PATH), stat.st_mtime_ns, stat.st_size)
    if _voice_library_cache is None or _voice_library_cache[0] != signature:
        _voice_library_cache = (signature, _read_voice_library())
    return _voice_library_cache[1]


def _load_voice_library() -> dict[str, Any]:
    """Private copy for callers that edit and save the library."""
    return copy.deepcopy(_voice_library_snapshot())


def _read_voice_library() -> dict[str, Any]:
    payload = read_json(VOICE_LIBRARY_PATH, default=None)
    if payload is None:
        return {"schema_version": VOICE_LIBRARY_SCHEMA_VERSION, "items": []}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="Voice library manifest must be a JSON object")
    schema_version = int(payload.get("schema_version") or 1)
    if schema_version != VOICE_LIBRARY_SCHEMA_VERSION:
        raise HTTPException(
            status_code=409,
            detail=f"Unsupported voice library schema: {schema_version}",
        )
    items = payload.get("items")
    if not isinstance(items, list):
        raise HTTPException(status_code=500, detail="Voice library items contract is invalid")
    return {
        "schema_version": VOICE_LIBRARY_SCHEMA_VERSION,
        "items": [_normalize_asset(item) for item in items if isinstance(item, dict)],
    }


def _find_asset(library: dict[str, Any], voice_key: str) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    for item in library["items"]:
        if str(item.get("voice_key") or "") == normalized_key:
            return item
    raise UiError(404, f"Managed voice not found: {voice_key}", "errors.voiceMissing", voice_key)


def _clip_status(clip: dict[str, Any]) -> tuple[bool, str | None]:
    path = _managed_file_path(str(clip.get("path") or ""))
    if not path.is_file():
        return False, "file_missing"
    if not str(clip.get("content_sha256") or ""):
        return False, "content_hash_missing"
    if clip.get("duration_ms") is None:
        return False, "duration_missing"
    return True, None


def _asset_summary(asset: dict[str, Any], *, include_clips: bool) -> dict[str, Any]:
    clips: list[dict[str, Any]] = []
    active_duration_ms = 0
    active_count = 0
    errors: list[dict[str, str]] = []
    for clip in asset["clips"]:
        exists, error = _clip_status(clip)
        enabled = clip["enabled"]
        duration_ms = int(clip.get("duration_ms") or 0)
        if enabled:
            active_count += 1
            active_duration_ms += duration_ms
            if error:
                errors.append({"clip_uid": clip["clip_uid"], "reason": error})
        clip_payload = {**clip, "file_exists": exists, "error": error}
        if include_clips:
            clips.append(clip_payload)

    asset_enabled = asset.get("enabled") is not False
    ready = asset_enabled and active_count > 0 and not errors
    if not asset_enabled:
        readiness = "disabled"
    elif errors:
        readiness = "error"
    elif active_count == 0:
        readiness = "empty"
    elif active_duration_ms >= round(REFERENCE_TARGET_SECONDS * 1000):
        readiness = "ready_120s"
    else:
        readiness = "ready_short"

    payload = {
        "id": asset["voice_key"],
        "voice_key": asset["voice_key"],
        "ref_audio": _managed_ref_audio(asset["voice_key"]),
        "display_name": asset["display_name"],
        "label": asset["display_name"],
        "notes": asset["notes"],
        "work": asset["work"],
        "gender": asset["gender"],
        "tags": asset["tags"],
        "enabled": asset_enabled,
        "asset_revision": asset["asset_revision"],
        "asset_fingerprint": asset["asset_fingerprint"],
        "clip_count": len(asset["clips"]),
        "active_clip_count": active_count,
        "total_duration_sec": round(active_duration_ms / 1000, 3),
        "effective_duration_sec": round(min(active_duration_ms / 1000, REFERENCE_TARGET_SECONDS), 3),
        "target_duration_sec": REFERENCE_TARGET_SECONDS,
        "readiness": readiness,
        "ready": ready,
        "errors": errors,
        "created_at": asset.get("created_at"),
        "updated_at": asset.get("updated_at"),
        "managed": True,
    }
    if include_clips:
        payload["clips"] = clips
    return payload


def list_voice_library_items() -> list[dict[str, Any]]:
    items = [_asset_summary(asset, include_clips=False) for asset in _voice_library_snapshot()["items"]]
    return sorted(items, key=lambda item: str(item["label"]).casefold())


def get_voice_library_item(voice_key: str) -> dict[str, Any]:
    return _asset_summary(_find_asset(_voice_library_snapshot(), voice_key), include_clips=True)


def list_managed_voice_items() -> list[dict[str, Any]]:
    return [
        {
            "id": item["ref_audio"],
            "voice_id": item["voice_key"],
            "voice_key": item["voice_key"],
            "label": item["display_name"],
            "display_name": item["display_name"],
            "path": item["ref_audio"],
            "notes": item["notes"],
            "work": item["work"],
            "gender": item["gender"],
            "tags": item["tags"],
            "clip_count": item["clip_count"],
            "effective_duration_sec": item["effective_duration_sec"],
            "target_duration_sec": item["target_duration_sec"],
            "readiness": item["readiness"],
            "managed": True,
        }
        for item in list_voice_library_items()
        if item["enabled"] and item["ready"]
    ]


def list_reference_voice_files() -> list[dict[str, Any]]:
    return list_managed_voice_items()


def build_voice_notes_text() -> str:
    female: list[str] = []
    male: list[str] = []
    other: list[str] = []
    for item in list_voice_library_items():
        if not item.get("enabled", True) or not item.get("ready"):
            continue
        tags = _normalize_tags(item.get("tags"))
        details = [value for value in [str(item.get("notes") or "").strip()] if value]
        work = str(item.get("work") or "").strip()
        if work:
            details.append(f"[작품: {work}]")
        if tags:
            details.append(f"[{', '.join(tags)}]")
        entry = f"- {item['ref_audio']}"
        if details:
            entry += f" — {' '.join(details)}"
        gender = _normalize_gender(item.get("gender"))
        if gender == "female":
            female.append(entry)
        elif gender == "male":
            male.append(entry)
        else:
            other.append(entry)
    sections: list[str] = []
    for heading, entries in (("여성", female), ("남성", male), ("기타", other)):
        if not entries:
            continue
        if sections:
            sections.append("")
        sections.extend([f"## {heading}", *entries])
    return "\n".join(sections)


def resolve_reference_voice_asset(ref_audio: str) -> dict[str, Any]:
    raw = str(ref_audio or "").strip()
    if not raw.startswith(MANAGED_VOICE_PREFIX):
        raise HTTPException(status_code=400, detail=f"Reference audio must be a managed voice key: {raw}")
    voice_key = raw[len(MANAGED_VOICE_PREFIX):].strip()
    asset = _find_asset(_voice_library_snapshot(), voice_key)
    if asset.get("enabled") is False:
        raise UiError(400, f"Managed voice is disabled: {raw}", "errors.voiceOff", raw)

    resolved_clips: list[dict[str, Any]] = []
    for clip in asset["clips"]:
        if not clip["enabled"]:
            continue
        path = _managed_file_path(clip["path"])
        if not path.is_file():
            raise UiError(400, f"Managed voice clip is missing: {clip['clip_uid']}", "errors.clipLost", clip['clip_uid'])
        duration_ms = clip.get("duration_ms")
        if duration_ms is None:
            raise UiError(
                400,
                f"Managed voice clip duration is missing: {clip['clip_uid']}",
                "errors.clipDuration",
                clip['clip_uid'],
            )
        resolved_clips.append(
            {
                "clip_uid": clip["clip_uid"],
                "path": str(path.resolve()),
                "content_sha256": clip["content_sha256"],
                "duration_ms": int(duration_ms),
            }
        )
    if not resolved_clips:
        raise UiError(400, f"Managed voice has no active clips: {raw}", "errors.noClips", raw)

    total_ms = sum(int(clip["duration_ms"]) for clip in resolved_clips)
    return {
        "voice_key": asset["voice_key"],
        "ref_audio": raw,
        "display_name": asset["display_name"],
        "asset_revision": asset["asset_revision"],
        "asset_fingerprint": asset["asset_fingerprint"],
        "reference_clips": resolved_clips,
        "ref_wavs": [clip["path"] for clip in resolved_clips],
        "raw_reference_seconds": round(total_ms / 1000, 3),
    }


def get_managed_voice_clip_audio_path(voice_key: str, clip_uid: str) -> Path:
    asset = _find_asset(_voice_library_snapshot(), voice_key)
    for clip in asset.get("clips") or []:
        if str(clip.get("clip_uid") or "") != str(clip_uid):
            continue
        path = _managed_file_path(str(clip.get("path") or ""))
        if not path.is_file():
            raise UiError(404, f"Managed voice clip not found: {clip_uid}", "errors.clipMissing", clip_uid)
        return path
    raise UiError(404, f"Managed voice clip not found: {clip_uid}", "errors.clipMissing", clip_uid)


def _collect_source_files(paths: Iterable[str]) -> list[tuple[Path, str]]:
    sources: list[tuple[Path, str]] = []
    for raw_path in paths:
        source = Path(str(raw_path or "").strip()).expanduser().resolve()
        if not source.is_file():
            raise UiError(400, f"Source audio not found: {source}", "errors.sourceLost", source)
        if source.suffix.lower() not in ALLOWED_REFERENCE_VOICE_SUFFIXES:
            raise UiError(
                400,
                f"Unsupported audio extension: {source.suffix.lower()}",
                "errors.extension",
                source.suffix.lower(),
            )
        sources.append((source, source.name))
    if not sources:
        raise UiError(400, "At least one source audio file is required", "errors.sourceRequired")
    return sources


def collect_reference_voice_folder(source_dir: str) -> list[tuple[Path, str]]:
    root = Path(str(source_dir or "").strip()).expanduser().resolve()
    if not root.is_dir():
        raise UiError(400, f"Source voice folder not found: {root}", "errors.sourceFolder", root)
    sources = [
        (path.resolve(), str(path.relative_to(root)).replace("\\", "/"))
        for path in sorted(root.rglob("*"), key=lambda item: str(item).casefold())
        if path.is_file() and path.suffix.lower() in ALLOWED_REFERENCE_VOICE_SUFFIXES
    ]
    if not sources:
        raise UiError(400, "No supported audio files found in selected folder", "errors.noSupported")
    return sources


def _import_clips(
    *,
    voice_key: str,
    sources: list[tuple[Path, str]],
    existing_clips: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    normalized_key = _slugify_voice_id(voice_key)
    staging_dir = _managed_file_path(f"assets/{normalized_key}/.staging_{uuid.uuid4().hex}")
    target_dir = _managed_file_path(f"assets/{normalized_key}/clips")
    staging_dir.mkdir(parents=True, exist_ok=False)
    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    known_hashes = {str(clip.get("content_sha256") or "") for clip in existing_clips}
    try:
        for source, source_relative_path in sources:
            content_hash = _sha256_file(source)
            if content_hash in known_hashes:
                skipped.append({"source_path": str(source), "reason": "duplicate_content", "content_sha256": content_hash})
                continue
            clip_uid = f"clip_{uuid.uuid4().hex}"
            suffix = _stored_suffix(source.suffix)
            staged = staging_dir / f"{clip_uid}{suffix}"
            shutil.copy2(source, staged)
            duration_ms = probe_audio_duration_ms(staged)
            imported.append(
                {
                    "clip_uid": clip_uid,
                    "path": f"assets/{normalized_key}/clips/{clip_uid}{suffix}",
                    "original_filename": source.name,
                    "source_relative_path": source_relative_path,
                    "content_sha256": content_hash,
                    "duration_ms": duration_ms,
                    "order": len(existing_clips) + len(imported),
                    "enabled": True,
                    "transcript": None,
                    "style_tags": [],
                    "created_at": _now_iso(),
                }
            )
            known_hashes.add(content_hash)

        if not imported and not existing_clips:
            raise UiError(400, "No unique, valid audio clips were imported", "errors.duplicateClips")
        target_dir.mkdir(parents=True, exist_ok=True)
        for clip in imported:
            staged = staging_dir / Path(str(clip["path"])).name
            staged.replace(_managed_file_path(str(clip["path"])))
        return imported, skipped
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


@_voice_library_operation()
def import_reference_voice_files(
    *,
    file_paths: list[str],
    voice_key: str | None = None,
    display_name: str | None = None,
    notes: str | None = None,
    work: str | None = None,
    gender: str | None = None,
    tags: Any = None,
    replace: bool = False,
    source_entries: list[tuple[Path, str]] | None = None,
) -> dict[str, Any]:
    sources = source_entries or _collect_source_files(file_paths)
    normalized_key = _slugify_voice_id(voice_key or display_name or sources[0][0].stem)
    library = _load_voice_library()
    existing = next((item for item in library["items"] if item["voice_key"] == normalized_key), None)
    if existing is not None and not replace:
        existing_clips = list(existing.get("clips") or [])
    else:
        existing_clips = []

    imported, skipped = _import_clips(
        voice_key=normalized_key,
        sources=sources,
        existing_clips=existing_clips,
    )
    now = _now_iso()
    next_clips = [*existing_clips, *imported]
    next_work = _normalize_work(work if work is not None else (existing or {}).get("work"))
    next_gender = _normalize_gender(
        gender if gender is not None else (existing or {}).get("gender"),
        status_code=400,
    )
    asset = {
        "voice_key": normalized_key,
        "display_name": str(display_name if display_name is not None else (existing or {}).get("display_name") or normalized_key).strip() or normalized_key,
        "notes": str(notes if notes is not None else (existing or {}).get("notes") or "").strip(),
        "work": next_work,
        "gender": next_gender,
        "tags": _normalize_voice_tags(
            tags if tags is not None else (existing or {}).get("tags"),
            work=next_work,
            gender=next_gender,
        ),
        "enabled": (existing or {}).get("enabled", True),
        "asset_revision": int((existing or {}).get("asset_revision") or 0) + 1,
        "clips": next_clips,
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
    }
    asset["asset_fingerprint"] = _asset_fingerprint(next_clips)
    next_items = [item for item in library["items"] if item["voice_key"] != normalized_key]
    _save_voice_library({"items": [*next_items, asset]})

    if replace and existing is not None:
        active_paths = {str(clip["path"]) for clip in next_clips}
        for old_clip in existing.get("clips") or []:
            old_relative = str(old_clip.get("path") or "")
            if old_relative and old_relative not in active_paths:
                _managed_file_path(old_relative).unlink(missing_ok=True)
    return {"item": get_voice_library_item(normalized_key), "items": list_voice_library_items(), "imported": imported, "skipped": skipped}


def import_reference_voice_folder(
    *,
    source_dir: str,
    voice_key: str | None = None,
    display_name: str | None = None,
    notes: str | None = None,
    work: str | None = None,
    gender: str | None = None,
    tags: Any = None,
    replace: bool = False,
) -> dict[str, Any]:
    sources = collect_reference_voice_folder(source_dir)
    return import_reference_voice_files(
        file_paths=[],
        voice_key=voice_key or Path(source_dir).resolve().name,
        display_name=display_name,
        notes=notes,
        work=work,
        gender=gender,
        tags=tags,
        replace=replace,
        source_entries=sources,
    )


@_voice_library_operation()
def update_reference_voice(voice_key: str, patch: dict[str, Any]) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    library = _load_voice_library()
    asset = _find_asset(library, normalized_key)
    work = _normalize_work(patch.get("work", asset.get("work")))
    gender = _normalize_gender(patch.get("gender", asset.get("gender")), status_code=400)
    updated = {
        **asset,
        "display_name": str(patch.get("display_name", asset.get("display_name") or normalized_key)).strip() or normalized_key,
        "notes": str(patch.get("notes", asset.get("notes") or "")).strip(),
        "work": work,
        "gender": gender,
        "tags": _normalize_voice_tags(patch.get("tags", asset.get("tags")), work=work, gender=gender),
        "enabled": bool(patch.get("enabled", asset.get("enabled", True))),
        "updated_at": _now_iso(),
    }
    next_items = [updated if item["voice_key"] == normalized_key else item for item in library["items"]]
    _save_voice_library({"items": next_items})
    return {"item": get_voice_library_item(normalized_key), "items": list_voice_library_items()}


@_voice_library_operation()
def update_reference_voice_clip(voice_key: str, clip_uid: str, patch: dict[str, Any]) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    library = _load_voice_library()
    asset = _find_asset(library, normalized_key)
    found = False
    clips: list[dict[str, Any]] = []
    for clip in asset.get("clips") or []:
        if str(clip.get("clip_uid") or "") != clip_uid:
            clips.append(clip)
            continue
        found = True
        clips.append(
            {
                **clip,
                "enabled": bool(patch.get("enabled", clip.get("enabled", True))),
                "transcript": str(patch.get("transcript", clip.get("transcript") or "")).strip() or None,
                "style_tags": _normalize_tags(patch.get("style_tags", clip.get("style_tags"))),
            }
        )
    if not found:
        raise UiError(404, f"Managed voice clip not found: {clip_uid}", "errors.clipMissing", clip_uid)
    updated = {**asset, "clips": clips, "asset_revision": int(asset["asset_revision"]) + 1, "updated_at": _now_iso()}
    updated["asset_fingerprint"] = _asset_fingerprint(clips)
    _save_voice_library({"items": [updated if item["voice_key"] == normalized_key else item for item in library["items"]]})
    return {"item": get_voice_library_item(normalized_key), "items": list_voice_library_items()}


@_voice_library_operation()
def reorder_reference_voice_clips(voice_key: str, clip_uids: list[str]) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    library = _load_voice_library()
    asset = _find_asset(library, normalized_key)
    existing = {str(clip["clip_uid"]): clip for clip in asset.get("clips") or []}
    if len(clip_uids) != len(existing) or set(clip_uids) != set(existing):
        raise HTTPException(status_code=400, detail="Clip order must contain every clip UID exactly once")
    clips = [{**existing[uid], "order": index} for index, uid in enumerate(clip_uids)]
    updated = {**asset, "clips": clips, "asset_revision": int(asset["asset_revision"]) + 1, "updated_at": _now_iso()}
    updated["asset_fingerprint"] = _asset_fingerprint(clips)
    _save_voice_library({"items": [updated if item["voice_key"] == normalized_key else item for item in library["items"]]})
    return {"item": get_voice_library_item(normalized_key), "items": list_voice_library_items()}


@_voice_library_operation()
def delete_reference_voice_clip(voice_key: str, clip_uid: str) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    library = _load_voice_library()
    asset = _find_asset(library, normalized_key)
    removed = next((clip for clip in asset.get("clips") or [] if str(clip.get("clip_uid")) == clip_uid), None)
    if removed is None:
        raise UiError(404, f"Managed voice clip not found: {clip_uid}", "errors.clipMissing", clip_uid)
    clips = [clip for clip in asset.get("clips") or [] if str(clip.get("clip_uid")) != clip_uid]
    clips = [{**clip, "order": index} for index, clip in enumerate(_ordered_clips(clips))]
    updated = {**asset, "clips": clips, "asset_revision": int(asset["asset_revision"]) + 1, "updated_at": _now_iso()}
    updated["asset_fingerprint"] = _asset_fingerprint(clips)
    _save_voice_library({"items": [updated if item["voice_key"] == normalized_key else item for item in library["items"]]})
    _managed_file_path(str(removed.get("path") or "")).unlink(missing_ok=True)
    return {"item": get_voice_library_item(normalized_key), "items": list_voice_library_items()}


def _project_directories() -> list[Path]:
    if not PROJECTS_DIR.is_dir():
        return []
    return sorted(
        (path for path in PROJECTS_DIR.iterdir() if path.is_dir()),
        key=lambda path: path.name.casefold(),
    )


def _read_project_cast(project_dir: Path) -> tuple[Path, dict[str, Any]]:
    cast_path = project_dir / "metadata" / "character_cast.json"
    cast = read_json(cast_path, default={})
    if not isinstance(cast, dict):
        raise ArtifactReadError(f"Character cast must be a JSON object: {cast_path}")
    items = cast.get("items") or []
    if not isinstance(items, list):
        raise ArtifactReadError(f"Character cast items must be a JSON array: {cast_path}")
    return cast_path, cast


def _find_reference_voice_usages(managed_ref: str, project_dirs: Iterable[Path]) -> list[dict[str, str]]:
    usages: list[dict[str, str]] = []
    for project_dir in project_dirs:
        _, cast = _read_project_cast(project_dir)
        for item in cast.get("items") or []:
            if not isinstance(item, dict) or str(item.get("ref_audio") or "") != managed_ref:
                continue
            speaker_key = str(item.get("speaker_key") or "")
            usages.append(
                {
                    "book_id": project_dir.name,
                    "speaker_key": speaker_key,
                    "name": str(item.get("name") or "").strip() or speaker_key,
                }
            )
    return usages


def list_reference_voice_usages(voice_key: str) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    library = _load_voice_library()
    _find_asset(library, normalized_key)
    managed_ref = _managed_ref_audio(normalized_key)
    return {
        "voice_key": normalized_key,
        "ref_audio": managed_ref,
        "items": _find_reference_voice_usages(managed_ref, _project_directories()),
    }


def _detach_reference_voice_from_casts(managed_ref: str, project_dirs: Iterable[Path]) -> None:
    for project_dir in project_dirs:
        cast_path, cast = _read_project_cast(project_dir)
        changed = False
        next_items: list[Any] = []
        for item in cast.get("items") or []:
            if isinstance(item, dict) and str(item.get("ref_audio") or "") == managed_ref:
                next_items.append({**item, "ref_audio": None})
                changed = True
            else:
                next_items.append(item)
        if changed:
            write_json(cast_path, {**cast, "items": next_items})


def delete_reference_voice(voice_key: str, *, detach_project_casts: bool = False) -> dict[str, Any]:
    normalized_key = _slugify_voice_id(voice_key)
    managed_ref = _managed_ref_audio(normalized_key)
    project_dirs = _project_directories()

    with ExitStack() as project_locks:
        for project_dir in project_dirs:
            project_locks.enter_context(
                acquire_project_operation(project_dir.name, "reference_voice_detach", blocking=True)
            )
        project_locks.enter_context(_VOICE_LIBRARY_LOCK)
        library = _load_voice_library()
        _find_asset(library, normalized_key)
        usages = _find_reference_voice_usages(managed_ref, project_dirs)
        if usages and not detach_project_casts:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "voice_asset_in_use",
                    "ui": {"code": "voice.inUse", "params": [len(usages), managed_ref]},
                    "message": f"Voice Asset is assigned to {len(usages)} project character(s): {managed_ref}",
                    "usages": usages,
                },
            )
        if usages:
            _detach_reference_voice_from_casts(managed_ref, project_dirs)

        next_items = [item for item in library["items"] if item["voice_key"] != normalized_key]
        _save_voice_library({"items": next_items})
        shutil.rmtree(_managed_file_path(f"assets/{normalized_key}"), ignore_errors=True)

    return {
        "items": list_voice_library_items(),
        "detached_usages": usages if detach_project_casts else [],
    }
