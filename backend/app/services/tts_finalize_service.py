from __future__ import annotations

import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from . import project_service
from .project_service import BookPaths
from .segment_identity_service import build_segment_audio_filename, build_segment_uid
from .segment_status_service import list_segment_audio_filenames
from .timeline_service import get_timeline, merge_timeline_entries
from .tts_audio_service import build_duration_warnings, build_timeline_manifest
from .timeline_storage_service import write_timeline_file
from ..utils.files import restore_backup_file, ensure_dir, read_json, write_json, replace_with_retry


def _required_audio_publish_items(
    *,
    project_segments_dir: Path,
    items: list[dict[str, Any]],
    generated_outputs: dict[int, Path],
) -> list[dict[str, Any]]:
    publish_items: list[dict[str, Any]] = []
    final_path_keys: set[str] = set()
    project_segments_root = project_segments_dir.resolve()
    for item in items:
        if bool(item.get("skip_tts", False)):
            continue
        speaker = str(item["speaker"])
        segment_no = int(item["segment_no"])
        segment_uid = str(item.get("segment_uid") or build_segment_uid(item))
        run_file = generated_outputs.get(segment_no)
        if run_file is None or not run_file.is_file():
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "tts_worker_output_missing",
                    "message": f"TTS worker output is missing for segment {segment_no}.",
                    "segment_no": segment_no,
                    "output_path": str(run_file) if run_file else None,
                },
            )
        final_file = (
            project_segments_dir / build_segment_audio_filename(segment_uid, speaker)
        ).resolve()
        if final_file.parent != project_segments_root:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "tts_publish_target_invalid",
                    "message": f"TTS output target escapes the audio segment directory: {final_file}",
                    "segment_no": segment_no,
                },
            )
        final_path_key = os.path.normcase(str(final_file))
        if final_path_key in final_path_keys:
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "tts_publish_target_duplicate",
                    "message": f"Multiple TTS outputs resolve to the same target: {final_file}",
                    "segment_no": segment_no,
                },
            )
        final_path_keys.add(final_path_key)
        publish_items.append(
            {
                "segment_no": segment_no,
                "segment_uid": segment_uid,
                "source": run_file,
                "target": final_file,
            }
        )
    return publish_items


def _build_generated_voice_snapshot(
    raw_voice_map: dict[str, Any],
    speaker_key: str | None,
    generation_settings_snapshot: dict[str, int | float | str | None],
) -> dict[str, Any] | None:
    if not speaker_key:
        return None
    voice_entry = raw_voice_map.get(str(speaker_key))
    if not isinstance(voice_entry, dict):
        return None

    clips = voice_entry.get("reference_clips") or []
    total_ms = sum(max(0, int(clip.get("duration_ms") or 0)) for clip in clips)
    max_ref_seconds = float(generation_settings_snapshot.get("max_ref_seconds") or 120.0)
    return {
        "asset_revision": voice_entry.get("asset_revision"),
        "asset_fingerprint": voice_entry.get("asset_fingerprint"),
        "effective_reference_seconds": round(min(total_ms / 1000, max_ref_seconds), 3),
        "clip_count": len(clips),
    }


def _build_generated_timeline_entries(
    *,
    paths: BookPaths,
    selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    generation_settings_snapshot: dict[str, int | float | str | None],
    timeline_manifest: dict[str, Any],
    generated_at: str,
) -> list[dict[str, Any]]:
    duration_by_segment = {
        int(item["segment_no"]): item.get("duration_ms")
        for item in timeline_manifest.get("items", [])
        if item.get("segment_no") is not None
    }
    voice_snapshot_by_speaker = {
        str(speaker_key): _build_generated_voice_snapshot(
            raw_voice_map,
            str(speaker_key),
            generation_settings_snapshot,
        )
        for speaker_key in raw_voice_map
    }
    return [
        {
            "segment_no": int(item["segment_no"]),
            "segment_uid": str(item.get("segment_uid") or build_segment_uid(item)),
            "speaker_key_snapshot": item.get("speaker"),
            "speaker_name_snapshot": (
                raw_voice_map.get(str(item.get("speaker") or ""), {}) or {}
            ).get("name")
            or item.get("speaker"),
            "ref_audio_snapshot": (
                raw_voice_map.get(str(item.get("speaker") or ""), {}) or {}
            ).get("ref_audio"),
            "voice_snapshot": voice_snapshot_by_speaker.get(str(item.get("speaker") or "")),
            "tts_text_snapshot": item.get("tts_text"),
            **({"inline_tag_snapshot": item["inline_tag"]} if "inline_tag" in item else {}),
            "skip_tts_snapshot": bool(item.get("skip_tts", False)),
            "generation_settings_snapshot": generation_settings_snapshot,
            "duration_ms": duration_by_segment.get(int(item["segment_no"])),
            "generated_at": generated_at,
        }
        for item in selected
    ]


def _replace_staged_file(staged: Path, target: Path) -> None:
    ensure_dir(target.parent)
    replace_with_retry(staged, target)


def _restore_tts_publish_backup(
    *,
    mutated_audio_paths: set[Path],
    audio_backups: dict[Path, Path],
    timeline_path: Path,
    timeline_existed: bool,
    timeline_backup: Path,
) -> None:
    for audio_path in mutated_audio_paths:
        backup_path = audio_backups.get(audio_path)
        if backup_path is not None:
            restore_backup_file(backup_path, audio_path)
        else:
            audio_path.unlink(missing_ok=True)

    if timeline_existed:
        restore_backup_file(timeline_backup, timeline_path)
    else:
        timeline_path.unlink(missing_ok=True)


def recover_tts_publish_transactions(workspace_dir: Path) -> None:
    """Roll back unfinished publishes; replay is safe if recovery itself is killed."""
    from .tts_runtime_service import _process_is_alive

    root = workspace_dir / "tts_publish_transactions"
    for transaction_dir in sorted(root.glob("*")):
        journal = read_json(transaction_dir / "journal.json")
        if journal is not None:
            if journal["schema_version"] != 1 or journal["state"] not in {"prepared", "committed"}:
                raise RuntimeError(f"Unsupported TTS publish journal: {transaction_dir}")
            if journal["owner_pid"] != os.getpid() and _process_is_alive(journal["owner_pid"]):
                raise RuntimeError(f"TTS publish is still active: {transaction_dir}")
            if journal["state"] == "prepared":
                _restore_tts_publish_backup(
                    mutated_audio_paths={Path(path) for path in journal["audio_paths"]},
                    audio_backups={Path(path): Path(backup) for path, backup in journal["audio_backups"].items()},
                    timeline_path=Path(journal["timeline_path"]),
                    timeline_existed=journal["timeline_existed"],
                    timeline_backup=Path(journal["timeline_backup"]),
                )
            # Mark rollback complete before removing backups. Interrupted cleanup
            # must never cause a later recovery to require already-removed backups.
            write_json(transaction_dir / "journal.json", {**journal, "state": "committed"})
        shutil.rmtree(transaction_dir)
    if root.exists():
        root.rmdir()


def recover_all_tts_publish_transactions() -> None:
    for root in project_service.LOCAL_PROJECT_WORKSPACE_ROOT.glob("*/tts_publish_transactions"):
        recover_tts_publish_transactions(root.parent)


def _existing_audio_paths(directory: Path, publish_items: list[dict[str, Any]]) -> set[Path]:
    prefixes = {f"{item['segment_uid']}_" for item in publish_items}
    if not prefixes:
        return set()
    # Both UIDs and speaker keys can contain underscores.
    lengths = {len(prefix) for prefix in prefixes}
    return {
        (directory / name).resolve()
        for name in list_segment_audio_filenames(directory)
        if name.endswith(".wav") and any(name[:n] in prefixes for n in lengths)
    }


def _publish_synthesis_transaction(
    book_id: str,
    *,
    paths: BookPaths,
    selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    generation_settings_snapshot: dict[str, int | float | str | None],
    generated_outputs: dict[int, Path],
    generated_at: str,
) -> dict[str, Any]:
    recover_tts_publish_transactions(paths.workspace_dir)
    publish_items = _required_audio_publish_items(
        project_segments_dir=paths.audio_segments_dir,
        items=selected,
        generated_outputs=generated_outputs,
    )
    # Backups are recovery assets, not disposable cache data.
    transaction_dir = paths.workspace_dir / "tts_publish_transactions" / uuid.uuid4().hex
    stage_audio_dir = transaction_dir / "stage" / "audio"
    staged_timeline_path = transaction_dir / "stage" / "timeline.json.gz"
    backup_audio_dir = transaction_dir / "backup" / "audio"
    timeline_backup_path = transaction_dir / "backup" / "timeline.json.gz"
    keep_transaction = False
    canonical_mutation_started = False
    mutated_audio_paths: set[Path] = set()
    audio_backups: dict[Path, Path] = {}
    timeline_existed = False

    try:
        ensure_dir(stage_audio_dir)
        for publish_item in publish_items:
            staged_path = stage_audio_dir / Path(publish_item["target"]).name
            shutil.copy2(Path(publish_item["source"]), staged_path)
            publish_item["staged"] = staged_path

        timeline_manifest = build_timeline_manifest(
            project_segments_dir=stage_audio_dir,
            items=selected,
        )
        warnings = build_duration_warnings(timeline_manifest.get("items", []))
        entries = _build_generated_timeline_entries(
            paths=paths,
            selected=selected,
            raw_voice_map=raw_voice_map,
            generation_settings_snapshot=generation_settings_snapshot,
            timeline_manifest=timeline_manifest,
            generated_at=generated_at,
        )
        timeline_payload = merge_timeline_entries(get_timeline(book_id), entries)
        write_timeline_file(staged_timeline_path, timeline_payload)

        final_paths = {Path(item["target"]) for item in publish_items}
        existing_audio_paths = _existing_audio_paths(paths.audio_segments_dir, publish_items)
        for audio_path in existing_audio_paths:
            if not audio_path.is_file():
                raise OSError(f"TTS publish target is not a regular file: {audio_path}")
        for audio_path in existing_audio_paths:
            backup_path = backup_audio_dir / audio_path.name
            ensure_dir(backup_path.parent)
            shutil.copy2(audio_path, backup_path)
            audio_backups[audio_path] = backup_path

        timeline_existed = paths.timeline_json.exists()
        if timeline_existed:
            if not paths.timeline_json.is_file():
                raise OSError(f"TTS timeline target is not a regular file: {paths.timeline_json}")
            ensure_dir(timeline_backup_path.parent)
            shutil.copy2(paths.timeline_json, timeline_backup_path)

        mutated_audio_paths = existing_audio_paths | final_paths
        journal = {
            "schema_version": 1,
            "owner_pid": os.getpid(),
            "state": "prepared",
            "audio_paths": [str(path) for path in sorted(mutated_audio_paths)],
            "audio_backups": {str(path): str(backup) for path, backup in audio_backups.items()},
            "timeline_path": str(paths.timeline_json),
            "timeline_existed": timeline_existed,
            "timeline_backup": str(timeline_backup_path),
        }
        write_json(transaction_dir / "journal.json", journal)
        canonical_mutation_started = True
        for publish_item in publish_items:
            _replace_staged_file(
                Path(publish_item["staged"]),
                Path(publish_item["target"]),
            )
        for obsolete_path in existing_audio_paths - final_paths:
            obsolete_path.unlink()
        _replace_staged_file(staged_timeline_path, paths.timeline_json)
        write_json(transaction_dir / "journal.json", {**journal, "state": "committed"})

        return {
            "published_segments": [str(item["target"]) for item in publish_items],
            "warnings": warnings,
        }
    except BaseException as publish_error:
        if canonical_mutation_started:
            try:
                _restore_tts_publish_backup(
                    mutated_audio_paths=mutated_audio_paths,
                    audio_backups=audio_backups,
                    timeline_path=paths.timeline_json,
                    timeline_existed=timeline_existed,
                    timeline_backup=timeline_backup_path,
                )
                write_json(transaction_dir / "journal.json", {**journal, "state": "committed"})
            except BaseException as rollback_error:
                keep_transaction = True
                raise RuntimeError(
                    "TTS publish failed and rollback could not complete. "
                    f"Backup retained at {transaction_dir / 'backup'}: {rollback_error}"
                ) from publish_error
        raise
    finally:
        if not keep_transaction:
            shutil.rmtree(transaction_dir, ignore_errors=True)
            try:
                transaction_dir.parent.rmdir()
            except OSError:
                pass


def finalize_synthesis_run(
    book_id: str,
    *,
    paths: BookPaths,
    selected: list[dict[str, Any]],
    raw_voice_map: dict[str, Any],
    generation_settings_snapshot: dict[str, int | float | str | None],
    generated_outputs: dict[int, Path],
) -> dict[str, Any]:
    return _publish_synthesis_transaction(
        book_id,
        paths=paths,
        selected=selected,
        raw_voice_map=raw_voice_map,
        generation_settings_snapshot=generation_settings_snapshot,
        generated_outputs=generated_outputs,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
