import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_chunks import load_script


class SkippedFileSecurityTests(unittest.TestCase):
    def setUp(self):
        self.cleanup = load_script("ncstatus-cleanup")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve()
        self.root = self.directory / "sync"
        self.root.mkdir()
        (self.root / "nested").mkdir()
        self.file = self.root / "nested" / "file"
        self.file.write_bytes(b"original")
        self.outside = self.directory / "outside"
        self.outside.write_bytes(b"outside")
        self.row = {"folder": "nested", "name": "file", "bytes": 8}

    def test_regular_files_resolve_without_reading_contents(self):
        with patch("builtins.open", side_effect=AssertionError("must not hydrate file")):
            self.assertEqual(self.cleanup.resolve(str(self.root), self.row), str(self.file))
        self.assertIsNone(self.cleanup.resolve(str(self.root), {"name": "nested"}))
        self.assertIsNone(self.cleanup.resolve(str(self.root), {"name": "missing"}))

    def test_leaf_symlinks_are_rejected_for_inside_outside_and_missing_targets(self):
        for name, target in (("inside", self.file), ("outside", self.outside),
                             ("broken", self.directory / "missing")):
            with self.subTest(name=name):
                (self.root / name).symlink_to(target)
                self.assertIsNone(self.cleanup.resolve(str(self.root), {"name": name}))
        self.assertEqual(self.file.read_bytes(), b"original")
        self.assertEqual(self.outside.read_bytes(), b"outside")

    def test_symlinked_parent_directories_are_rejected_even_inside_root(self):
        (self.root / "alias").symlink_to(self.root / "nested", target_is_directory=True)
        (self.root / "escape").symlink_to(self.directory, target_is_directory=True)
        for folder, name in (("alias", "file"), ("escape", "outside")):
            with self.subTest(folder=folder):
                self.assertIsNone(self.cleanup.resolve(str(self.root), {
                    "folder": folder, "name": name}))

    def test_absolute_and_traversal_rows_are_rejected(self):
        for row in ({"folder": "..", "name": "outside"},
                    {"folder": "nested/..", "name": "outside"},
                    {"folder": str(self.directory), "name": "outside"},
                    {"name": str(self.outside)}, {"name": "../outside"},
                    {"name": ""}, {"name": ".."}):
            with self.subTest(row=row):
                self.assertIsNone(self.cleanup.resolve(str(self.root), row))

    def run_cleanup(self, change=None):
        trash = self.directory / "trash"
        trash.mkdir()
        moved = []

        def move(path, resulting, error):
            os.rename(path, trash / "file")
            moved.append(path)
            return True, None, None

        manager = SimpleNamespace(trashItemAtURL_resultingItemURL_error_=move)
        foundation = SimpleNamespace(
            NSFileManager=SimpleNamespace(defaultManager=lambda: manager),
            NSURL=SimpleNamespace(fileURLWithPath_=lambda path: path))
        calls = 0

        def dialog(script):
            nonlocal calls
            calls += 1
            if calls == 1:
                return "nested/file   (8 B)"
            if change:
                change()
            return "button returned:Move to Trash"

        fresh_rows = [] if change == "no-longer-skipped" else [self.row]
        if isinstance(change, str):
            change = None
        with patch.object(self.cleanup, "read_skipped", side_effect=[
                (str(self.root), [self.row]), (str(self.root), fresh_rows)]), \
             patch.object(self.cleanup, "osa", side_effect=dialog), \
             patch.object(self.cleanup, "note"), \
             patch.dict("sys.modules", {"Foundation": foundation}), \
             patch("sys.argv", ["ncstatus-cleanup"]):
            result = self.cleanup.main()
        return result, moved, trash

    def test_unchanged_selected_regular_file_is_trashed(self):
        result, moved, trash = self.run_cleanup()
        self.assertEqual(result, 0)
        self.assertEqual(moved, [str(self.file)])
        self.assertFalse(self.file.exists())
        self.assertEqual((trash / "file").read_bytes(), b"original")

    def test_file_replaced_by_symlink_during_confirmation_is_not_trashed(self):
        def change():
            self.file.unlink()
            self.file.symlink_to(self.outside)

        result, moved, _ = self.run_cleanup(change)
        self.assertEqual((result, moved), (1, []))
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(self.outside.read_bytes(), b"outside")

    def test_parent_replaced_by_inside_symlink_during_confirmation_is_not_trashed(self):
        def change():
            self.file.parent.rename(self.root / "saved")
            (self.root / "nested").symlink_to(self.root / "saved", target_is_directory=True)

        result, moved, _ = self.run_cleanup(change)
        self.assertEqual((result, moved), (1, []))
        self.assertEqual((self.root / "saved" / "file").read_bytes(), b"original")

    def test_replacement_regular_file_during_confirmation_is_not_trashed(self):
        def change():
            self.file.rename(self.root / "saved")
            self.file.write_bytes(b"replacement")

        result, moved, _ = self.run_cleanup(change)
        self.assertEqual((result, moved), (1, []))
        self.assertEqual(self.file.read_bytes(), b"replacement")

    def test_file_no_longer_skipped_is_not_trashed(self):
        result, moved, _ = self.run_cleanup("no-longer-skipped")
        self.assertEqual((result, moved), (1, []))
        self.assertEqual(self.file.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
