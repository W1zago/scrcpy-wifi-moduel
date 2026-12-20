"""Тести tools/updater.py: версії, розпакування архіву, apply-скрипт."""
import importlib.util
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("updater", str(ROOT / "tools" / "updater.py"))
updater = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(updater)


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


class VersionTest(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(updater.is_newer("1.3.0", "1.2.0"))
        self.assertTrue(updater.is_newer("v1.10", "1.9.9"))
        self.assertFalse(updater.is_newer("1.2.0", "1.2.0"))
        self.assertFalse(updater.is_newer("1.1.9", "1.2"))


class StageArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_strips_top_level_dir(self):
        arc = self.tmp / "a.zip"
        arc.write_bytes(_zip({"scrcpy-wifi-module-win/VERSION": "9.9.9",
                              "scrcpy-wifi-module-win/tools/x.py": "x"}))
        st = updater.stage_archive(arc, self.tmp / "staging")
        self.assertEqual((st / "VERSION").read_text(), "9.9.9")
        self.assertTrue((st / "tools" / "x.py").is_file())

    def test_rejects_path_traversal(self):
        arc = self.tmp / "evil.zip"
        arc.write_bytes(_zip({"VERSION": "1", "../evil.txt": "boom"}))
        with self.assertRaises(RuntimeError):
            updater.stage_archive(arc, self.tmp / "staging")
        self.assertFalse((self.tmp / "evil.txt").exists())


class ApplyScriptTest(unittest.TestCase):
    def test_wait_and_relaunch(self):
        script = updater.write_apply_script("/tmp/staging", "9.9.9", wait_pid=4242,
                                            relaunch="START_UI")
        try:
            text = script.read_text(encoding="utf-8")
            self.assertIn("4242", text)
            self.assertIn("START_UI", text)
            self.assertIn("9.9.9", text)
        finally:
            script.unlink()

    def test_plain_script_has_no_relaunch(self):
        script = updater.write_apply_script("/tmp/staging", "9.9.9")
        try:
            text = script.read_text(encoding="utf-8")
            # Linux script legitimately mentions START_UI.sh in its chmod line,
            # so look for the relaunch command itself, not the launcher name.
            self.assertNotIn('start ""' if os.name == "nt" else "setsid", text)
            self.assertNotIn("WAITPID" if os.name == "nt" else "kill -0", text)
        finally:
            script.unlink()

    def test_removes_whole_temp_dir(self):
        """Скрипт прибирає теку mkdtemp цілком (не лише staging у ній)."""
        tmp = Path(tempfile.gettempdir()) / (updater.TMP_PREFIX + "test")
        script = updater.write_apply_script(tmp / "staging", "9.9.9")
        try:
            text = script.read_text(encoding="utf-8")
            cleanup = f'rmdir /S /Q "{tmp}"' if os.name == "nt" else f'rm -rf "{tmp}";'
            self.assertIn(cleanup, text)
        finally:
            script.unlink()


if __name__ == "__main__":
    unittest.main()
