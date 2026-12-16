"""Device-local package catalog and listening records, independent of production."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import LOCAL_RUNTIME_ROOT

LIBRARY_ROOT = LOCAL_RUNTIME_ROOT / "library"
DATABASE_PATH = LOCAL_RUNTIME_ROOT / "listening.sqlite3"
PACKAGE_PREFIX = "package:"
# reading/current is shared; legacy reading/position contains device-local layout.
SYNCED_KINDS = ("playback", "bookmark", "scrap", "reading")


def is_package_entry(entry_id: str) -> bool:
    return entry_id.startswith(PACKAGE_PREFIX)


def package_book_id(entry_id: str) -> str:
    if not is_package_entry(entry_id):
        raise ValueError(f"Not a package entry: {entry_id}")
    return entry_id[len(PACKAGE_PREFIX):]


@contextmanager
def database():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE_PATH, timeout=30)) as connection, connection:
        connection.row_factory = sqlite3.Row
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in {0, 1, 2}:
            raise ValueError(f"Unsupported listening database schema: {version}")
        if version < 2:
            connection.executescript("""
            CREATE TABLE IF NOT EXISTS packages (
                book_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                manifest TEXT NOT NULL, imported_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listening_records (
                book_id TEXT NOT NULL, kind TEXT NOT NULL, record_id TEXT NOT NULL,
                value TEXT NOT NULL, updated_at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (book_id, kind, record_id)
            );
            CREATE TABLE IF NOT EXISTS package_shelf (
                book_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                summary TEXT NOT NULL, position_uid TEXT
            );
            PRAGMA user_version = 2;
            """)
        yield connection


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def get_package_manifest(entry_id: str) -> dict[str, Any]:
    with database() as connection:
        row = connection.execute("SELECT manifest FROM packages WHERE book_id = ?", (package_book_id(entry_id),)).fetchone()
    if row is None:
        raise UiError(404, f"Package not imported: {entry_id}", "errors.notImported", entry_id)
    return json.loads(row["manifest"])


def get_package_directory(entry_id: str) -> Path:
    return resolve_package(entry_id)[1]


def resolve_package(entry_id: str, version: int | None = None) -> tuple[dict[str, Any], Path]:
    manifest = get_package_manifest(entry_id)
    root = LIBRARY_ROOT / manifest["book_id"] / "versions" / str(version or manifest["package_version"])
    if version is not None and version != manifest["package_version"]:
        if not (root / "manifest.json").is_file():
            raise UiError(404, f"Package version not installed: {version}", "errors.notInstalled", version)
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    return manifest, root


def _package_summary(manifest: dict, uid: str | None) -> dict:
    chapters = manifest["chapters"]
    total = sum(len(chapter["items"]) for chapter in chapters)
    generated = total_ms = 0
    start_ms = duration_ms = None
    for chapter in chapters:
        if "audio_file" not in chapter:
            continue
        generated += len(chapter["items"])
        if uid and start_ms is None:
            item = next((item for item in chapter["items"] if item["segment_uid"] == uid), None)
            if item:
                start_ms = total_ms + item["start_ms"]
                duration_ms = item["duration_ms"]
        total_ms += chapter["duration_ms"]
    book = manifest["book"]
    return {
        "book": {
            **book,
            "id": PACKAGE_PREFIX + manifest["book_id"],
            "book_id": manifest["book_id"],
            "source_kind": "package",
            "can_produce": False,
            "package_version": manifest["package_version"],
            "library": {
                **book.get("library", {}),
                "chapter_count": len(chapters),
                "character_count": sum(len(item["text"]) for chapter in chapters for item in chapter["items"]),
                "voice_total_count": total,
                "voice_generated_count": generated,
                "voice_generation_percent": round(100 * generated / max(1, total)),
                "extract_progress_percent": 100,
            },
        },
        "total_ms": total_ms, "start_ms": start_ms, "duration_ms": duration_ms,
    }


def _package_record(summary: dict, position: dict | None, player: dict | None, favorite: dict | None) -> dict:
    total_ms = summary["total_ms"]
    resolved = position is None or summary["start_ms"] is not None
    elapsed_ms = 0
    if position and resolved:
        elapsed_ms = summary["start_ms"] + min(position["offset_ms"], summary["duration_ms"])
    rate = player["playbackRate"] if player else 1
    return {
        **summary["book"], "favorite": favorite["favorite"] if favorite else False,
        "listening": {
            "percent": round(elapsed_ms / total_ms * 100, 1) if total_ms and resolved else None,
            "remaining_ms": max(0, round((total_ms - elapsed_ms) / rate)) if total_ms and resolved else None,
            "total_ms": total_ms, "position_resolved": resolved, "has_position": position is not None,
        },
    }


def package_book_record(manifest: dict, *, importing: sqlite3.Connection | None = None) -> dict:
    with database() if importing is None else nullcontext(importing) as db:
        records = {(row["kind"], row["record_id"]): json.loads(row["value"]) for row in db.execute("""
            SELECT kind, record_id, value FROM listening_records WHERE book_id=? AND deleted=0
            AND ((kind='playback' AND record_id='position') OR (kind='settings' AND record_id IN ('player','favorite')))
        """, (manifest["book_id"],))}
        position = records.get(("playback", "position"))
        uid = position["segment_uid"] if position else None
        summary = _package_summary(manifest, uid)
        if importing is not None:
            _save_summary(db, manifest, uid, summary)
    return _package_record(summary, position, records.get(("settings", "player")), records.get(("settings", "favorite")))


def _save_summary(connection: sqlite3.Connection, manifest: dict, uid: str | None, summary: dict):
    connection.execute("INSERT OR REPLACE INTO package_shelf VALUES (?, ?, ?, ?)",
                       (manifest["book_id"], manifest["package_version"], json.dumps(summary, ensure_ascii=False), uid))


def package_ids() -> list[str]:
    with database() as connection:
        return [row["book_id"] for row in connection.execute("SELECT book_id FROM packages ORDER BY imported_at DESC")]


def list_package_books(book_ids: list[str] | None = None) -> list[dict[str, Any]]:
    books = []
    where = f"WHERE p.book_id IN ({','.join('?' for _ in book_ids)})" if book_ids is not None else ""
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute(f"""
            SELECT p.book_id, p.imported_at, s.summary, s.position_uid,
                   pos.value AS position, player.value AS player, fav.value AS favorite
            FROM packages p
            LEFT JOIN package_shelf s ON s.book_id=p.book_id AND s.version=p.version
            LEFT JOIN listening_records pos ON pos.book_id=p.book_id AND pos.kind='playback'
                AND pos.record_id='position' AND pos.deleted=0
            LEFT JOIN listening_records player ON player.book_id=p.book_id AND player.kind='settings'
                AND player.record_id='player' AND player.deleted=0
            LEFT JOIN listening_records fav ON fav.book_id=p.book_id AND fav.kind='settings'
                AND fav.record_id='favorite' AND fav.deleted=0
            {where}
            ORDER BY p.imported_at DESC
        """, book_ids or [])
        for row in rows:
            position = json.loads(row["position"]) if row["position"] else None
            uid = position["segment_uid"] if position else None
            # Upgrade legacy rows one at a time. Offsets and speeds do not change the UID's time range.
            if row["summary"] is None or (uid and uid != row["position_uid"]):
                raw = connection.execute("SELECT manifest FROM packages WHERE book_id=?", (row["book_id"],)).fetchone()
                manifest = json.loads(raw["manifest"])
                summary = _package_summary(manifest, uid)
                _save_summary(connection, manifest, uid, summary)
            else:
                summary = json.loads(row["summary"])
            book = _package_record(summary, position, json.loads(row["player"]) if row["player"] else None,
                                   json.loads(row["favorite"]) if row["favorite"] else None)
            book["imported_at"] = row["imported_at"]
            books.append(book)
    return books


def put_record(book_id: str, kind: str, record_id: str, value: dict[str, Any], *, deleted: bool = False,
               if_absent: bool = False, updated_at: str | None = None) -> dict[str, Any] | None:
    # Python 3.10 needs an explicit UTC offset for JavaScript's ISO timestamps.
    stamp = datetime.fromisoformat(updated_at.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="microseconds") if updated_at else now_iso()
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute("SELECT value, updated_at, deleted FROM listening_records WHERE book_id=? AND kind=? AND record_id=?",
                                      (book_id, kind, record_id)).fetchone()
        if previous is not None and (if_absent or previous["updated_at"] > stamp or
                                     (json.loads(previous["value"]) == value and bool(previous["deleted"]) == deleted)):
            return None if previous["deleted"] else {**json.loads(previous["value"]), "updated_at": previous["updated_at"]}
        connection.execute(
            "INSERT OR REPLACE INTO listening_records VALUES (?, ?, ?, ?, ?, ?)",
            (book_id, kind, record_id, json.dumps(value, ensure_ascii=False, sort_keys=True), stamp, int(deleted)),
        )
    return None if deleted else {**value, "updated_at": stamp}


def _now_after(*stamps: str) -> str:
    latest = max(datetime.fromisoformat(stamp.replace("Z", "+00:00")) for stamp in stamps)
    later = latest.astimezone(timezone.utc) + timedelta(microseconds=1)
    return max(now_iso(), later.isoformat(timespec="microseconds"))


def update_mark(book_id: str, kind: str, record_id: str, changes: dict, *, deleted: bool = False) -> None:
    """Apply a local edit to the latest mark, even when its author's clock is ahead."""
    key = (book_id, kind, record_id)
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT value, updated_at FROM listening_records WHERE book_id=? AND kind=? AND record_id=? AND deleted=0",
            key).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"{kind} not found")
        value = json.loads(row["value"])
        updated = value | changes
        if not deleted and updated == value:
            return
        connection.execute(
            "UPDATE listening_records SET value=?, updated_at=?, deleted=? WHERE book_id=? AND kind=? AND record_id=?",
            (json.dumps(updated, ensure_ascii=False, sort_keys=True), _now_after(row["updated_at"]), int(deleted), *key))


def save_position_choice(book_id: str, kind: str, record_id: str, remote_stamp: str, cloud_value: dict | None) -> None:
    """The player may have moved since the dialog opened. The choice supersedes both positions."""
    key = (book_id, kind, record_id)
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        local = connection.execute(
            "SELECT value, updated_at, deleted FROM listening_records WHERE book_id=? AND kind=? AND record_id=?",
            key).fetchone()
        stamp = _now_after(local["updated_at"], remote_stamp)
        value = local["value"] if cloud_value is None else json.dumps(cloud_value, ensure_ascii=False, sort_keys=True)
        connection.execute(
            "UPDATE listening_records SET value=?, updated_at=?, deleted=? WHERE book_id=? AND kind=? AND record_id=?",
            (value, stamp, local["deleted"] if cloud_value is None else 0, *key))


def has_package(book_id: str) -> bool:
    with database() as connection:
        return connection.execute("SELECT 1 FROM packages WHERE book_id=?", (book_id,)).fetchone() is not None


def get_record(book_id: str, kind: str, record_id: str) -> dict[str, Any] | None:
    with database() as connection:
        row = connection.execute("SELECT value, updated_at FROM listening_records WHERE book_id=? AND kind=? AND record_id=? AND deleted=0",
                                 (book_id, kind, record_id)).fetchone()
    return {**json.loads(row["value"]), "updated_at": row["updated_at"]} if row else None


def state_book_id(entry_id: str) -> str:
    """A Studio project and its packages are the same book for listening state."""
    return package_book_id(entry_id) if is_package_entry(entry_id) else entry_id


def book_state(entry_id: str) -> dict[str, Any]:
    with database() as connection:
        rows = connection.execute("SELECT kind, record_id, value, updated_at FROM listening_records WHERE book_id=? AND deleted=0",
                                  (state_book_id(entry_id),)).fetchall()
    return {f"{row['kind']}/{row['record_id']}": {**json.loads(row["value"]), "updated_at": row["updated_at"]} for row in rows}


def get_records(book_id: str, kind: str) -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute(
            "SELECT value, updated_at FROM listening_records WHERE book_id=? AND kind=? AND deleted=0 ORDER BY updated_at",
            (book_id, kind),
        ).fetchall()
    return [{**json.loads(row["value"]), "updated_at": row["updated_at"]} for row in rows]


def remove_package(entry_id: str) -> dict[str, Any]:
    # Removing a shelf entry preserves listening records and version files. A
    # later import restores the same book and records without content recovery.
    book_id = package_book_id(entry_id)
    with database() as connection:
        connection.execute("DELETE FROM package_shelf WHERE book_id=?", (book_id,))
        connection.execute("DELETE FROM packages WHERE book_id=?", (book_id,))
    return {"id": entry_id, "deleted": True}
