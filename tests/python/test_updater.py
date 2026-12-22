"""Тести tools/updater.py: версії, розпакування архіву, apply-скрипт."""
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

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


class ApplyRunTest(unittest.TestCase):
    """Скрипт справді виконується — у тимчасовій «установці», не в репозиторії."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "app dir"
        self.staging = self.tmp / (updater.TMP_PREFIX + "x") / "staging"
        self._files(self.root, {
            "VERSION": "1.0.0", "README.md": "old", "tools/a.py": "old", "tools/gone.py": "old",
            "ui/main.js": "old", "ui/node_modules/dep/index.js": "keep",
            "build/devices.json": "keep", "logs/scrcpy-wifi.log": "keep", "my notes.txt": "keep"})
        self._files(self.staging, {
            "VERSION": "2.0.0", "README.md": "new", "tools/a.py": "new", "tools/b.py": "new",
            "ui/main.js": "new"})
        for name, value in (("ROOT", self.root), ("VERSION_FILE", self.root / "VERSION")):
            p = mock.patch.object(updater, name, value)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def _files(base, files):
        for name, text in files.items():
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def _read(self, name):
        path = self.root / name
        return path.read_text(encoding="utf-8").strip() if path.exists() else None

    def _apply(self, edit=lambda text: text):
        script = updater.write_apply_script(self.staging, "2.0.0")
        # вікно з помилкою в тесті не відкриваємо
        lines = [l for l in edit(script.read_bytes().decode("utf-8")).split("\n")
                 if not l.startswith('start "Update failed"') and "notify-send" not in l]
        script.write_bytes("\n".join(lines).encode("utf-8"))
        cmd = ["cmd", "/c", str(script)] if os.name == "nt" else ["bash", str(script)]
        subprocess.run(cmd, cwd=str(self.root), stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)

    def _check_user_files(self):
        for name in ("ui/node_modules/dep/index.js", "build/devices.json",
                     "logs/scrcpy-wifi.log", "my notes.txt"):
            self.assertEqual(self._read(name), "keep", name)

    def test_update_replaces_removes_and_keeps_user_files(self):
        self._apply()
        self.assertEqual(self._read("VERSION"), "2.0.0")
        for name in ("README.md", "tools/a.py", "tools/b.py", "ui/main.js"):
            self.assertEqual(self._read(name), "new", name)
        self.assertIsNone(self._read("tools/gone.py"))
        self._check_user_files()
        for name in ("README.md", "tools/a.py", "tools/gone.py", "ui/main.js"):
            self.assertEqual(self._read("backup_v1.0.0/" + name), "old", name)
        self.assertEqual(self._read("backup_v1.0.0/VERSION"), "1.0.0")
        self.assertFalse((self.root / "backup_v1.0.0/ui/node_modules").exists())
        self.assertFalse(self.staging.parent.exists())
        self.assertFalse(list(self.root.glob("apply_update.*")))

    def _check_rolled_back(self):
        self.assertEqual(self._read("VERSION"), "1.0.0")
        for name in ("README.md", "tools/a.py", "tools/gone.py", "ui/main.js"):
            self.assertEqual(self._read(name), "old", name)
        self.assertIsNone(self._read("tools/b.py"))
        self._check_user_files()
        self.assertIn("FAILED", self._read("logs/update.log"))

    @unittest.skipUnless(os.name == "nt", "блокування файлів — лише Windows")
    def test_locked_file_rolls_back(self):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        # читання + FILE_SHARE_READ: скопіювати в резерв можна, перезаписати — ні
        h = k.CreateFileW(str(self.root / "tools" / "a.py"), 0x80000000, 1, None, 3, 0, None)
        try:
            self._apply(lambda text: text.replace("/W:2", "/W:1"))
        finally:
            k.CloseHandle(wintypes.HANDLE(h))
        self._check_rolled_back()

    @unittest.skipIf(os.name == "nt", "лише Linux")
    def test_copy_failure_rolls_back(self):
        self._apply(lambda text: text.replace(
            'if cp -r --remove-destination "$STAGING/." ./',
            'if cp -r --remove-destination "$STAGING/." ./ && false'))
        self._check_rolled_back()


if __name__ == "__main__":
    unittest.main()
