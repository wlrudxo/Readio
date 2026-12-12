from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException

from app.services import library_folder_service as folders


def members(layout: dict) -> dict[str, list[str]]:
    return {folder["name"]: folder["book_ids"] for folder in layout["folders"]}


class LibraryFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.path = Path(temp_dir.name) / "library_folders.json"
        path_patch = patch.object(folders, "LIBRARY_FOLDERS_PATH", self.path)
        path_patch.start()
        self.addCleanup(path_patch.stop)

    def test_book_belongs_to_one_folder(self) -> None:
        folders.create_folder("project", " 魔女の旅々 ", ["a", "b"])
        layout = folders.create_folder("project", "読了", ["b", "c"])
        self.assertEqual(members(layout), {"魔女の旅々": ["a"], "読了": ["b", "c"]})

        folders.move_books("project", ["c"], None)
        folders.forget_book("a")
        self.assertEqual(members(folders.get_layouts()["project"]), {"魔女の旅々": [], "読了": ["b"]})

    def test_sections_are_independent(self) -> None:
        folders.create_folder("project", "studio", ["a"])
        folders.set_order("package", ["pkg:x"])
        layouts = folders.get_layouts()
        self.assertEqual(members(layouts["project"]), {"studio": ["a"]})
        self.assertEqual(layouts["package"], {"order": ["pkg:x"], "folders": []})

    def test_merge_takes_the_target_position_and_delete_restores_books(self) -> None:
        folders.set_order("project", ["x", "a", "y"])
        layout = folders.create_folder("project", "pair", ["a", "b"], replace_entry="a")
        folder_id = layout["folders"][0]["id"]
        self.assertEqual(layout["order"], ["x", f"folder:{folder_id}", "y"])

        layout = folders.delete_folder("project", folder_id)
        self.assertEqual(layout, {"order": ["x", "a", "b", "y"], "folders": []})

    def test_folder_reorder_requires_the_same_books(self) -> None:
        folder_id = folders.create_folder("project", "f", ["a", "b"])["folders"][0]["id"]
        self.assertEqual(folders.set_folder_books("project", folder_id, ["b", "a"])["folders"][0]["book_ids"], ["b", "a"])
        with self.assertRaises(HTTPException):
            folders.set_folder_books("project", folder_id, ["a"])

    def test_version_one_layout_becomes_studio(self) -> None:
        folder = {"id": "f1", "name": "old", "book_ids": ["a"]}
        self.path.write_text(json.dumps({"version": 1, "order": ["folder:f1"], "folders": [folder]}), encoding="utf-8")
        layouts = folders.get_layouts()
        self.assertEqual(layouts["project"], {"order": ["folder:f1"], "folders": [folder]})
        self.assertEqual(layouts["package"], {"order": [], "folders": []})

        folders.set_order("package", ["pkg:x"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["version"], 2)
        self.assertEqual(folders.get_layouts()["project"]["folders"], [folder])

    def test_rejects_unknown_folder_and_empty_name(self) -> None:
        with self.assertRaises(HTTPException):
            folders.move_books("project", ["a"], "missing")
        with self.assertRaises(HTTPException):
            folders.create_folder("project", "   ", [])


if __name__ == "__main__":
    unittest.main()
