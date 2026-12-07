from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from test_chunks import load_script
from test_swiftbar import load_plugin


class StateWriteSecurityTests(unittest.TestCase):
    def setUp(self):
        self.core = load_script("ncstatus")
        self.plugin = load_plugin()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.state = self.directory / "samples.json"
        self.plugin.CACHE_DIR = str(self.directory)
        self.plugin.MENU_CACHE = str(self.directory / "menu.json")
        self.plugin.LINES[:] = ["Safe menu"]

    def test_preplanted_temporary_symlinks_do_not_corrupt_other_files(self):
        victim = self.directory / "victim"
        victim.write_bytes(b"important data")
        state_link = Path(str(self.state) + ".tmp")
        menu_link = Path(self.plugin.MENU_CACHE + ".tmp")
        state_link.symlink_to(victim)
        menu_link.symlink_to(victim)
        samples = [{"t": 123}]
        chunks = {"t": 456, "data": {"bytes": 99}}
        self.core.save_history(str(self.state), samples, chunks)
        self.plugin.save_cache(True)
        self.assertEqual(victim.read_bytes(), b"important data")
        self.assertTrue(state_link.is_symlink())
        self.assertTrue(menu_link.is_symlink())
        self.assertEqual(self.core.load_history(str(self.state)), samples)
        self.assertEqual(self.core.load_chunks(str(self.state)), chunks)
        self.assertEqual(self.plugin.load_cache()["out"], "Safe menu")
        for path in (self.state, Path(self.plugin.MENU_CACHE)):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_destination_symlink_is_replaced_not_followed(self):
        victim = self.directory / "victim"
        victim.write_text("unchanged")
        self.state.symlink_to(victim)
        self.core.save_history(str(self.state), [{"t": 1}])
        self.assertFalse(self.state.is_symlink())
        self.assertEqual(victim.read_text(), "unchanged")
        self.assertEqual(self.core.load_history(str(self.state)), [{"t": 1}])

    def test_failed_replace_preserves_previous_data_and_removes_temporary_files(self):
        self.core.save_history(str(self.state), [{"t": 1}])
        self.plugin.save_cache(False)
        self.plugin.LINES[:] = ["New menu"]
        with patch("os.replace", side_effect=PermissionError("denied")):
            self.core.save_history(str(self.state), [{"t": 2}])
            self.plugin.save_cache(True)
        self.assertEqual(self.core.load_history(str(self.state)), [{"t": 1}])
        self.assertEqual(self.plugin.load_cache()["out"], "Safe menu")
        self.assertEqual(list(self.directory.glob(".ncstatus-*")), [])

    def test_serialization_failure_also_removes_temporary_file(self):
        with self.assertRaises(TypeError):
            self.core.save_history(str(self.state), [object()])
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_concurrent_writers_leave_complete_json_without_temporary_files(self):
        def save(number):
            self.core.save_history(str(self.state), [{"t": number}])
            self.plugin.save_cache(False)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(save, range(12)))
        samples = json.loads(self.state.read_text())["samples"]
        self.assertIn(samples, [[{"t": number}] for number in range(12)])
        self.assertEqual(self.plugin.load_cache()["out"], "Safe menu")
        self.assertEqual(list(self.directory.glob(".ncstatus-*")), [])


if __name__ == "__main__":
    unittest.main()
