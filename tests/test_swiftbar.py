import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_plugin():
    spec = importlib.util.spec_from_file_location("swiftbar_plugin", ROOT / "swiftbar-plugin.py")
    module = importlib.util.module_from_spec(spec)
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "")):
        spec.loader.exec_module(module)
    return module


class SwiftBarSecurityTests(unittest.TestCase):
    def setUp(self):
        self.plugin = load_plugin()

    def test_untrusted_filenames_cannot_add_actions_or_rows(self):
        payloads = [
            'file\nInjected | bash=touch param1=pwned\nend',
            'file\rInjected | bash=sh',
            'file|bash=sh',
            'file" bash=sh',
            'file\\" bash=sh',
            'file\x1b[31m',
            'file\u2028Injected',
        ]
        with tempfile.TemporaryDirectory() as directory:
            for name in payloads:
                with self.subTest(name=name):
                    Path(directory, name).touch()
                    self.plugin.LINES.clear()
                    data = {"root": directory, "progress": {"state": "error"},
                            "not_on_server": {"files": 1, "gave_up": 1, "bytes": 1,
                                              "file_list": [{"folder": "", "name": name,
                                                             "bytes": 1, "gave_up": True}]}}
                    proc = subprocess.CompletedProcess([], 0, json.dumps(data), "")
                    output = io.StringIO()
                    with patch.object(self.plugin, "load_cache", return_value=None), \
                         patch.object(self.plugin, "save_cache"), \
                         patch.object(self.plugin.subprocess, "run", return_value=proc), \
                         contextlib.redirect_stdout(output):
                        self.plugin.main()
                    rows = output.getvalue().splitlines()
                    self.assertEqual(len(rows), len(self.plugin.LINES))
                    self.assertFalse(any(" | " in row and "bash=sh" in row for row in rows))
                    self.assertFalse(any(" | " in row and "param1=pwned" in row for row in rows))
                    self.assertFalse(any(row.startswith("Injected |") for row in rows))

    def test_ordinary_unicode_paths_keep_exact_finder_arguments(self):
        path = "/tmp/Some folder/日本語.txt"
        self.plugin.emit("file", **self.plugin.open_folder(path))
        self.assertIn('param1="' + path + '"', self.plugin.LINES[-1])
        with patch.object(self.plugin.os.path, "lexists", return_value=True):
            self.plugin.emit("file", **self.plugin.reveal_file(path))
        self.assertIn('param1=-R param2="' + path + '"', self.plugin.LINES[-1])

    def test_old_cached_menu_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            self.plugin.MENU_CACHE = str(Path(directory, "menu.json"))
            Path(self.plugin.MENU_CACHE).write_text(json.dumps({
                "dark": self.plugin.DARK_NOW, "out": "Injected | bash=/bin/sh"}))
            self.assertIsNone(self.plugin.load_cache())
            self.plugin.CACHE_DIR = directory
            self.plugin.emit("Safe menu")
            self.plugin.save_cache(False)
            self.assertEqual(self.plugin.load_cache()["out"], "Safe menu")


if __name__ == "__main__":
    unittest.main()
