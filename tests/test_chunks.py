import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ROOT / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class ChunkCleanupTests(unittest.TestCase):
    def setUp(self):
        self.cleanup = load_script("ncstatus-cleanup")
        self.core = load_script("ncstatus")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.cleanup.CHUNK_DIR = str(self.directory)
        self.old = time.time() - 1200
        self.tree = self.make_tree("__fpfsdocIDold")

    def make_tree(self, name):
        tree = self.directory / name
        (tree / "nested").mkdir(parents=True)
        (tree / "nested" / "chunk").write_bytes(b"data")
        for path in (tree / "nested" / "chunk", tree / "nested", tree):
            os.utime(path, (self.old, self.old))
        return tree

    def candidates(self, *trees):
        return {tree.name: self.cleanup.staging_snapshot(str(tree))[0] for tree in trees}

    def state(self):
        return {"progress": {"state": "ok"}, "chunk_cache": {
            "path": str(self.directory), "bytes": 4, "dirs": 1,
            "files": 1, "newest_mtime": self.old}}

    def test_report_measures_descendant_file_and_directory_activity(self):
        for path in (self.tree / "nested" / "chunk", self.tree / "nested"):
            with self.subTest(path=path):
                os.utime(path, None)
                report = self.core.chunk_cache(str(self.directory))
                self.assertGreater(report["newest_mtime"], self.old + 600)
                self.assertEqual(report["bytes"], 4)
                os.utime(path, (self.old, self.old))

    def test_confirmed_quiet_tree_deleted_but_new_entries_and_links_survive(self):
        outside = self.directory / "outside"
        outside.mkdir()
        (outside / "keep").write_bytes(b"keep")
        (self.tree / "link").symlink_to(outside, target_is_directory=True)
        os.utime(self.tree, (self.old, self.old))
        # A newly created symlink is activity too; make its own timestamp old.
        os.utime(self.tree / "link", (self.old, self.old), follow_symlinks=False)
        candidates = self.candidates(self.tree)
        late = self.make_tree("__fpfsdocIDlate")
        (self.directory / "__fpfsdocIDlink").symlink_to(outside, target_is_directory=True)
        with patch.object(self.cleanup, "client_running", return_value=False):
            removed, _, failures = self.cleanup.purge_staging(str(self.directory), candidates)
        self.assertEqual((removed, failures), (1, []))
        self.assertFalse(self.tree.exists())
        self.assertEqual((outside / "keep").read_bytes(), b"keep")
        self.assertTrue(late.exists())
        self.assertTrue((self.directory / "__fpfsdocIDlink").is_symlink())
        self.assertEqual(list(self.directory.glob(".ncstatus-cleanup-*")), [])

    def test_changed_nested_chunk_is_retained_even_with_old_parent_mtime(self):
        candidates = self.candidates(self.tree)
        (self.tree / "nested" / "chunk").write_bytes(b"new upload")
        with patch.object(self.cleanup, "client_running", return_value=False):
            removed, _, failures = self.cleanup.purge_staging(str(self.directory), candidates)
        self.assertEqual(removed, 0)
        self.assertTrue(failures)
        self.assertEqual((self.tree / "nested" / "chunk").read_bytes(), b"new upload")

    def test_restarted_client_before_or_after_quarantine_preserves_data(self):
        for checks in ([True], [False, True]):
            with self.subTest(checks=checks):
                tree = self.make_tree("__fpfsdocIDrestart" + str(len(checks)))
                with patch.object(self.cleanup, "client_running", side_effect=checks):
                    removed, _, failures = self.cleanup.purge_staging(
                        str(self.directory), self.candidates(tree))
                self.assertEqual(removed, 0)
                self.assertTrue(failures)
                if len(checks) == 1:
                    self.assertTrue((tree / "nested" / "chunk").exists())
                else:
                    held = list(self.directory.glob(".ncstatus-cleanup-*/staging/nested/chunk"))
                    self.assertEqual(len(held), 1)
                    self.assertEqual(held[0].read_bytes(), b"data")
                    self.assertIn(str(held[0].parents[1]), failures[0])

    def test_new_upload_at_original_name_is_not_deleted(self):
        candidates = self.candidates(self.tree)
        rename = os.rename

        def start_upload(source, destination):
            rename(source, destination)
            self.tree.mkdir()
            (self.tree / "new").write_bytes(b"active upload")

        with patch.object(self.cleanup.os, "rename", side_effect=start_upload), \
             patch.object(self.cleanup, "client_running", return_value=False):
            removed, _, failures = self.cleanup.purge_staging(str(self.directory), candidates)
        self.assertEqual((removed, failures), (1, []))
        self.assertEqual((self.tree / "new").read_bytes(), b"active upload")

    def test_restart_between_candidates_leaves_remaining_tree(self):
        second = self.make_tree("__fpfsdocIDsecond")
        with patch.object(self.cleanup, "client_running", side_effect=[False, False, True]):
            removed, _, failures = self.cleanup.purge_staging(
                str(self.directory), self.candidates(self.tree, second))
        self.assertEqual(removed, 1)
        self.assertTrue(failures)
        self.assertTrue(second.exists())

    def test_recent_descendant_blocks_cleanup_despite_old_report(self):
        (self.tree / "nested" / "chunk").write_bytes(b"active")
        with patch.object(self.cleanup, "read_state", return_value=self.state()), \
             patch.object(self.cleanup, "client_running", return_value=False), \
             patch.object(self.cleanup, "note"), patch.object(self.cleanup, "osa") as dialog:
            self.assertEqual(self.cleanup.clean_chunks(), 1)
        dialog.assert_not_called()
        self.assertTrue(self.tree.exists())

    def test_confirmation_rechecks_state_process_and_tree(self):
        for change in ("state", "process", "tree", "late"):
            with self.subTest(change=change):
                current = self.state()
                fresh = self.state()
                if change == "state":
                    fresh["progress"]["state"] = "syncing"

                def confirm(script):
                    if change == "tree":
                        (self.tree / "nested" / "chunk").write_bytes(b"active")
                    if change == "late":
                        self.make_tree("__fpfsdocIDduringdialog")
                    return "button returned:Execute"

                checks = [False, True] if change == "process" else None
                with patch.object(self.cleanup, "read_state", side_effect=[current, fresh]), \
                     patch.object(self.cleanup, "client_running", side_effect=checks,
                                  return_value=False), \
                     patch.object(self.cleanup, "osa", side_effect=confirm), \
                     patch.object(self.cleanup, "note"):
                    result = self.cleanup.clean_chunks()
                if change == "late":
                    self.assertEqual(result, 0)
                    self.assertTrue((self.directory / "__fpfsdocIDduringdialog").exists())
                else:
                    self.assertEqual(result, 1)
                    self.assertTrue(self.tree.exists())
                # Restore the original candidate for the next independent case.
                if self.tree.exists():
                    (self.tree / "nested" / "chunk").write_bytes(b"data")
                    for path in (self.tree / "nested" / "chunk", self.tree / "nested", self.tree):
                        os.utime(path, (self.old, self.old))

    def test_deletion_error_keeps_quarantined_data_and_reports_location(self):
        with patch.object(self.cleanup, "client_running", return_value=False), \
             patch.object(self.cleanup.shutil, "rmtree", side_effect=PermissionError("denied")):
            removed, _, failures = self.cleanup.purge_staging(
                str(self.directory), self.candidates(self.tree))
        self.assertEqual(removed, 0)
        held = next(self.directory.glob(".ncstatus-cleanup-*/staging/nested/chunk"))
        self.assertEqual(held.read_bytes(), b"data")
        self.assertIn(str(held.parents[2]), failures[0])


if __name__ == "__main__":
    unittest.main()
