"""Запуск вікна, коли його пакети ще не встановлено (чиста установка)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from scrcpy_wifi import adb, electron, settings  # noqa: E402


class FirstRunTest(unittest.TestCase):
    def setUp(self):
        self.ui = Path(tempfile.mkdtemp())
        self.boxes = []
        self.answer = 0
        for obj, name, value in (
                (electron, "message_box", lambda text, *a: self.boxes.append(text) or self.answer),
                (electron.webbrowser, "open", lambda url: None),
                (settings, "HIDDEN", True)):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _launch(self, npm="npm", install=None):
        with mock.patch.object(electron.shutil, "which", lambda n: npm), \
                mock.patch.object(electron.subprocess, "run", side_effect=install) as run:
            return electron.electron_launch_cmd(self.ui), run

    def test_no_node_is_explained(self):
        cmd, run = self._launch(npm=None)
        self.assertIsNone(cmd)
        self.assertIn("Node.js", self.boxes[0])
        run.assert_not_called()

    def test_declined_install_does_not_start_npm(self):
        cmd, run = self._launch()
        self.assertIsNone(cmd)
        run.assert_not_called()

    def test_install_then_start(self):
        self.answer = electron.IDYES

        def install(cmd, **kw):
            exe = electron._electron_bin_path(self.ui)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"")
            return mock.Mock(returncode=0)
        cmd, run = self._launch(install=install)
        self.assertEqual(cmd[-2:], [str(self.ui), "--parent-python"])
        self.assertEqual(run.call_count, 1)

    def test_failed_install_is_reported(self):
        self.answer = electron.IDYES
        cmd, _ = self._launch(install=lambda cmd, **kw: mock.Mock(returncode=1))
        self.assertIsNone(cmd)
        self.assertEqual(len(self.boxes), 2)


class UsbSerialTest(unittest.TestCase):
    def test_ip_is_asked_from_the_given_phone(self):
        with mock.patch.object(adb.subprocess, "run") as run:
            run.return_value = mock.Mock(stdout="inet 192.168.1.7/24", returncode=0)
            self.assertEqual(adb.detect_phone_ips("ABC"), ["192.168.1.7"])
        self.assertTrue(all(c.args[0][:3] == ["adb", "-s", "ABC"] for c in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
