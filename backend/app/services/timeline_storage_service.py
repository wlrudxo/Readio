"""timeline.json.gz v2: repeated voice/settings snapshots are stored once in shared tables."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ..utils.files import ArtifactReadError, read_json, write_json

SCHEMA_VERSION = 2
SNAPSHOTS = {
    "voice_snapshot": "voice_snapshots",
    "generation_settings_snapshot": "generation_settings_snapshots",
}
GROUPS = ("items", "unresolved_items")


def decode_timeline(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ArtifactReadError(f"Unsupported timeline schema: {payload.get('schema_version')!r}")
    result: dict[str, Any] = {}
    for group in GROUPS:
        if group not in payload:
            continue
        expanded = []
        for item in payload[group]:
            entry = dict(item)
            for field, pool in SNAPSHOTS.items():
                key = entry.pop(field + "_id", None)
                if key is not None:
                    # Copy so consumers cannot mutate other entries through the shared table.
                    entry[field] = copy.deepcopy(payload[pool][key])
            expanded.append(entry)
        result[group] = expanded
    return result


def encode_timeline(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    tables: dict[str, dict[str, Any]] = {pool: {} for pool in SNAPSHOTS.values()}
    indexes: dict[str, dict[str, str]] = {pool: {} for pool in SNAPSHOTS.values()}
    for group in GROUPS:
        if group not in payload:
            continue
        result[group] = []
        for item in payload[group]:
            entry = dict(item)
            for field, pool in SNAPSHOTS.items():
                if field not in entry:
                    continue
                value = entry.pop(field)
                identity = json.dumps(value, sort_keys=True, ensure_ascii=False)
                if identity not in indexes[pool]:
                    indexes[pool][identity] = str(len(tables[pool]) + 1)
                    tables[pool][indexes[pool][identity]] = value
                entry[field + "_id"] = indexes[pool][identity]
            result[group].append(entry)
    result.update(tables)
    return result


def read_timeline_file(path: Path) -> dict[str, Any]:
    return decode_timeline(read_json(path, default={"schema_version": SCHEMA_VERSION, "items": []}))


def write_timeline_file(path: Path, payload: dict[str, Any]) -> None:
    write_json(path, encode_timeline(payload))
