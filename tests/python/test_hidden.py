"""Прихований запуск: лог у файл, ротація, вікно з помилкою."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from scrcpy_wifi import hidden  # noqa: E402

_CHILD = r'''
import subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scrcpy_wifi import hidden
log, prev = Path(sys.argv[2]), Path(sys.argv[3])
hidden.setup_hidden_logging(log, prev)
print("from python")
subprocess.run([sys.executable, "-c", "print('from child')"])
print("stdin tty:", sys.stdin.isatty(), "read:", repr(sys.stdin.read()))
'''


class HiddenLoggingTest(unittest.TestCase):
    def test_output_of_python_and_children_goes_to_log_and_rotates(self):
        with tempfile.TemporaryDirectory() as d:
            log, prev = Path(d) / "logs" / "a.log", Path(d) / "logs" / "a.prev.log"
            log.parent.mkdir()
            log.write_text("old run\n", encoding="utf-8")
            r = subprocess.run([sys.executable, "-c", _CHILD, str(ROOT / "tools"), str(log), str(prev)],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "")
            text = log.read_text(encoding="utf-8")
            self.assertIn("from python", text)
            self.assertIn("from child", text)
            self.assertIn("stdin tty: False read: ''", text)
            self.assertEqual(prev.read_text(encoding="utf-8"), "old run\n")


class ReportFailureTest(unittest.TestCase):
    def test_message_box_names_log_and_code(self):
        shown = []
        hidden.report_failure(3, log_file=Path("X:/logs/x.log"),
                              message_box=lambda text, title, flags: shown.append(text) or 7)
        self.assertEqual(len(shown), 1)
        self.assertIn("3", shown[0])
        self.assertIn(str(Path("X:/logs/x.log")), shown[0])

    def test_run_hidden_reports_only_on_error(self):
        calls = []
        orig_setup, orig_report = hidden.setup_hidden_logging, hidden.report_failure
        hidden.setup_hidden_logging = lambda: None
        hidden.report_failure = lambda rc: calls.append(rc)
        try:
            self.assertEqual(hidden.run_hidden(lambda: 0), 0)
            self.assertEqual(hidden.run_hidden(lambda: 2), 2)

            def boom():
                raise RuntimeError("x")
            with open(os.devnull, "w") as null:
                err, sys.stderr = sys.stderr, null
                try:
                    self.assertEqual(hidden.run_hidden(boom), 1)
                finally:
                    sys.stderr = err
        finally:
            hidden.setup_hidden_logging, hidden.report_failure = orig_setup, orig_report
        self.assertEqual(calls, [2, 1])


if __name__ == "__main__":
    unittest.main()
