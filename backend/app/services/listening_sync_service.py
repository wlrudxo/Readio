"""Merge per-device listening snapshots through the user's Google Drive folder.

Every device (each PC and Readio) owns one file `listening_sync/<device_id>.json`:

    {"schema_version": 2, "device_id": "...", "records": [
        {"book_id", "kind", "record_id", "value": {...}, "updated_at", "deleted": 0 | 1}, ...]}

Only SYNCED_KINDS are exchanged. `updated_at` is UTC ISO-8601 with microseconds and
"+00:00", so string order is time order; a record replaces another only when strictly newer.
SQLite stays authoritative offline; Google Drive only transports the files.
Deleted rows retain their key and timestamp but travel with an empty value object.
`reading/current` shares only {segment_uid}; legacy `reading/position` holds this PC's layout
and is never transported. Reading and playback positions have independent choices.

A newer position on a different sentence of a book on this PC is not applied; `sync_state`
returns it as a conflict and `choose_position` applies the user's choice, as Readio does.
"""
from __future__ import annotations

import json
import threading
from uuid import uuid4

from ..config import DATA_DIR, LOCAL_RUNTIME_ROOT
from ..utils.files import read_json, write_json
from . import bookmark_service as marks
from . import listening_library_service as library

SYNC_SCHEMA_VERSION = 2
SYNC_ROOT = DATA_DIR / "listening_sync"
DEVICE_PATH = LOCAL_RUNTIME_ROOT / "listening_device.json"
_sync_lock = threading.Lock()


def _latest_peer_records(snapshots: list[dict], device_id: str) -> list[dict]:
    # Check every schema before mutating the DB so an outdated device fails loudly.
    newest = {}
    for snapshot in snapshots:
        if snapshot["schema_version"] != SYNC_SCHEMA_VERSION:
            raise ValueError(f"Unsupported listening sync schema from device {snapshot['device_id']}: "
                             f"{snapshot['schema_version']}. Update the app on that device.")
        if snapshot["device_id"] == device_id:
            continue
        for record in snapshot["records"]:
            if record["kind"] not in library.SYNCED_KINDS or (record["kind"] == "reading" and record["record_id"] != "current"):
                continue
            key = (record["book_id"], record["kind"], record["record_id"])
            if key not in newest or record["updated_at"] > newest[key]["updated_at"]:
                newest[key] = record
    return list(newest.values())


def _merge_records(records: list[dict]) -> tuple[list[dict], list[tuple[str, dict, dict]], set[str]]:
    conflicts = []
    changed = set()
    placeholders = ",".join("?" * len(library.SYNCED_KINDS))
    with library.database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        installed = {row[0] for row in connection.execute("SELECT book_id FROM packages")}
        # Migrate the old PC layout's sentence once; keep its path/page data local.
        legacy = connection.execute("""
            SELECT * FROM listening_records AS layout WHERE kind='reading' AND record_id='position'
            AND NOT EXISTS (SELECT 1 FROM listening_records AS current WHERE current.book_id=layout.book_id
                            AND current.kind='reading' AND current.record_id='current')
        """).fetchall()
        for row in legacy:
            uid = json.loads(row["value"]).get("segmentUid")
            if uid and not row["deleted"]:
                connection.execute("INSERT INTO listening_records VALUES (?, 'reading', 'current', ?, ?, 0)",
                                   (row["book_id"], json.dumps({"segment_uid": uid}), row["updated_at"]))
                changed.add(row["book_id"])
        for record in records:
            if record["kind"] in {"playback", "reading"} and not record["deleted"]:
                local = connection.execute(
                    "SELECT value, updated_at, deleted FROM listening_records WHERE book_id=? AND kind=? AND record_id=?",
                    (record["book_id"], record["kind"], record["record_id"])).fetchone()
                if local and record["updated_at"] <= local["updated_at"]:
                    continue
                if local and not local["deleted"]:
                    position = json.loads(local["value"])
                    if position["segment_uid"] != record["value"]["segment_uid"]:
                        entry = marks.book_entry(record["book_id"], installed)
                        if entry:
                            conflicts.append((entry, record, position))
                            continue
            result = connection.execute("""
                INSERT INTO listening_records VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(book_id, kind, record_id) DO UPDATE SET
                    value=excluded.value, updated_at=excluded.updated_at, deleted=excluded.deleted
                WHERE excluded.updated_at > listening_records.updated_at
            """, (record["book_id"], record["kind"], record["record_id"],
                  json.dumps(record["value"], ensure_ascii=False, sort_keys=True),
                  record["updated_at"], record["deleted"]))
            if result.rowcount:
                changed.add(record["book_id"])
        rows = connection.execute(
            f"SELECT * FROM listening_records WHERE kind IN ({placeholders}) AND (kind != 'reading' OR record_id = 'current') ORDER BY book_id, kind, record_id",
            library.SYNCED_KINDS,
        ).fetchall()
    merged = [{**dict(row), "value": {} if row["deleted"] else json.loads(row["value"])} for row in rows]
    return merged, conflicts, changed


def sync_state() -> dict:
    with _sync_lock:
        changed = set()
        try:
            if not DEVICE_PATH.exists():
                write_json(DEVICE_PATH, {"device_id": uuid4().hex})
            device_id = read_json(DEVICE_PATH)["device_id"]
            SYNC_ROOT.mkdir(parents=True, exist_ok=True)
            snapshots = [read_json(path) for path in sorted(SYNC_ROOT.glob("*.json"))]
            incoming = _latest_peer_records(snapshots, device_id)
            records, conflicts, changed = _merge_records(incoming)
            own = {"schema_version": SYNC_SCHEMA_VERSION, "device_id": device_id, "records": records}
            # Rewriting an unchanged file would still make Google Drive for desktop upload it again.
            if own not in snapshots:
                write_json(SYNC_ROOT / f"{device_id}.json", own)
            return {"status": "synced", "updated_at": library.now_iso(), "record_count": len(records),
                    "changed_book_ids": sorted(changed), "conflicts": [
                {"book_id": record["book_id"],
                 "kind": record["kind"],
                 **marks.position_labels(entry, local, "current"),
                 **marks.position_labels(entry, record["value"], "cloud"),
                 "value": record["value"], "updated_at": record["updated_at"]}
                for entry, record, local in conflicts]}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return {"status": "error", "message": str(exc), "changed_book_ids": sorted(changed)}


def choose_position(book_id: str, keep: str, value: dict, updated_at: str, kind: str = "playback") -> dict:
    """Applies the cloud position, or restamps this PC's so it wins elsewhere, then syncs again."""
    record_id = "current" if kind == "reading" else "position"
    library.save_position_choice(book_id, kind, record_id, updated_at, value if keep == "cloud" else None)
    return sync_state()
