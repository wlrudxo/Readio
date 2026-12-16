"""Library shelf layout: user-named folders and the user's manual order, shared across PCs.

``config/library_folders.json`` holds one independent layout per library section
(``project`` = Studio, ``package`` = Audiobooks):
``{"version": 2, "sections": {"project": {"order": [...], "folders": [{"id", "name", "book_ids"}]}, "package": {...}}}``.

- ``book_ids`` and ``order`` use library entry ids (project ids or package entry ids).
- ``order`` is the top-level manual order; folders appear in it as ``folder:<id>``. Entries the
  shelf does not know yet (new imports) are placed by the client; stale entries are ignored.
- A book belongs to at most one folder; ``book_ids`` is the folder's manual order.

Version 1 had a single layout (``order`` added later); it belonged to Studio.
"""
from __future__ import annotations

import threading
import uuid
from typing import Any, Literal

from fastapi import HTTPException

from ..ui_error import UiError
from ..config import SHARED_CONFIG_DIR
from ..utils.files import read_json, write_json

LIBRARY_FOLDERS_PATH = SHARED_CONFIG_DIR / "library_folders.json"
FOLDER_ENTRY_PREFIX = "folder:"
Section = Literal["project", "package"]
SECTIONS: tuple[Section, ...] = ("project", "package")
_lock = threading.Lock()


def _empty_layout() -> dict[str, Any]:
    return {"order": [], "folders": []}


def _read_all() -> dict[str, dict[str, Any]]:
    payload = read_json(LIBRARY_FOLDERS_PATH, default={"version": 2, "sections": {}})
    if payload.get("version") == 1:
        sections = {"project": {"order": payload.get("order", []), "folders": payload["folders"]}}
    elif payload.get("version") == 2:
        sections = payload["sections"]
    else:
        raise HTTPException(status_code=500, detail=f"Unsupported library folders version: {LIBRARY_FOLDERS_PATH}")
    return {section: sections.get(section) or _empty_layout() for section in SECTIONS}


def _update(section: Section, change) -> dict[str, Any]:
    """Apply ``change(layout)`` to one section under the lock and persist the file."""
    with _lock:
        sections = _read_all()
        change(sections[section])
        write_json(LIBRARY_FOLDERS_PATH, {"version": 2, "sections": sections})
        return sections[section]


def _clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise UiError(400, "Folder name is empty", "errors.folderEmpty")
    return cleaned


def _find(layout: dict[str, Any], folder_id: str) -> dict[str, Any]:
    for folder in layout["folders"]:
        if folder["id"] == folder_id:
            return folder
    raise UiError(404, f"Folder not found: {folder_id}", "errors.folderMissing", folder_id)


def get_layouts() -> dict[str, dict[str, Any]]:
    with _lock:
        return _read_all()


def create_folder(section: Section, name: str, book_ids: list[str], *, replace_entry: str | None = None) -> dict[str, Any]:
    """Create a folder holding ``book_ids``; with ``replace_entry`` it takes that entry's place in the order."""
    cleaned = _clean_name(name)

    def change(layout: dict[str, Any]) -> None:
        folder = {"id": uuid.uuid4().hex, "name": cleaned, "book_ids": []}
        layout["folders"].append(folder)
        _move(layout, book_ids, folder)
        entry = FOLDER_ENTRY_PREFIX + folder["id"]
        if replace_entry in layout["order"]:
            layout["order"][layout["order"].index(replace_entry)] = entry
        else:
            layout["order"].insert(0, entry)

    return _update(section, change)


def rename_folder(section: Section, folder_id: str, name: str) -> dict[str, Any]:
    cleaned = _clean_name(name)
    return _update(section, lambda layout: _find(layout, folder_id).update(name=cleaned))


def delete_folder(section: Section, folder_id: str) -> dict[str, Any]:
    """Remove the folder; its books return to the top level where the folder was."""

    def change(layout: dict[str, Any]) -> None:
        folder = _find(layout, folder_id)
        layout["folders"] = [item for item in layout["folders"] if item is not folder]
        entry = FOLDER_ENTRY_PREFIX + folder_id
        if entry in layout["order"]:
            index = layout["order"].index(entry)
            layout["order"][index:index + 1] = folder["book_ids"]

    return _update(section, change)


def move_books(section: Section, book_ids: list[str], folder_id: str | None) -> dict[str, Any]:
    """Move books into ``folder_id``, or out of any folder when it is None."""
    return _update(section, lambda layout: _move(layout, book_ids, _find(layout, folder_id) if folder_id else None))


def set_order(section: Section, order: list[str]) -> dict[str, Any]:
    return _update(section, lambda layout: layout.update(order=list(dict.fromkeys(order))))


def set_folder_books(section: Section, folder_id: str, book_ids: list[str]) -> dict[str, Any]:
    """Reorder a folder; ``book_ids`` must be exactly the folder's current books."""

    def change(layout: dict[str, Any]) -> None:
        folder = _find(layout, folder_id)
        if sorted(book_ids) != sorted(folder["book_ids"]):
            raise UiError(409, f"Folder books changed: {folder_id}", "errors.folderChanged", folder_id)
        folder["book_ids"] = book_ids

    return _update(section, change)


def forget_book(book_id: str) -> None:
    """Drop a deleted book from its folder and the order."""
    with _lock:
        sections = _read_all()
        touched = False
        for layout in sections.values():
            if book_id in layout["order"] or any(book_id in folder["book_ids"] for folder in layout["folders"]):
                _move(layout, [book_id], None)
                layout["order"] = [entry for entry in layout["order"] if entry != book_id]
                touched = True
        if touched:
            write_json(LIBRARY_FOLDERS_PATH, {"version": 2, "sections": sections})


def _move(layout: dict[str, Any], book_ids: list[str], target: dict[str, Any] | None) -> None:
    moving = set(book_ids)
    for folder in layout["folders"]:
        if folder is not target:
            folder["book_ids"] = [book_id for book_id in folder["book_ids"] if book_id not in moving]
    if target is not None:
        target["book_ids"].extend(book_id for book_id in dict.fromkeys(book_ids) if book_id not in target["book_ids"])
