"""Після закриття scrcpy вікно програми відкривається знову (якщо телефон вибрали у вікні)."""
import argparse
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import cli, settings  # noqa: E402


def _args(**kw):
    base = dict(dry_run=False, no_scrcpy=False, quality="auto", scrcpy_args="--select-usb",
                adb_port=5555, scan_ports="", mdns_timeout=2.5, scan_timeout=0.45)
    base.update(kw)
    return argparse.Namespace(**base)


class WindowLoopTest(unittest.TestCase):
    def setUp(self):
        self.started = []
        patches = [
            mock.patch.object(cli, "decide_quality", lambda args, host, fake: ([], 0)),
            mock.patch.object(cli, "run_scrcpy_supervised", self._scrcpy),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, settings, "PICKED_IN_WINDOW", False)
        self.addCleanup(setattr, settings, "UI_QUALITY", "")
        self.scrcpy_rc = 0

    def _scrcpy(self, cmd, ip=None, port=None, **kw):
        self.started.append((ip, port))
        return self.scrcpy_rc

    def test_reopens_window_and_runs_next_pick(self):
        settings.PICKED_IN_WINDOW = True
        picks = iter([("192.168.0.50", 37000, True), ("", 0, False)])
        rc = cli._plain_scrcpy_with_window(_args(), "192.168.0.10", 5555, False, True, "auto",
                                           pick_window=lambda: next(picks))
        self.assertEqual(rc, 0)
        self.assertEqual(self.started, [("192.168.0.10", 5555), ("192.168.0.50", 37000)])

    def test_no_reopen_when_not_picked_in_window(self):
        settings.PICKED_IN_WINDOW = False
        calls = []
        cli._plain_scrcpy_with_window(_args(), "192.168.0.10", 5555, False, True, "auto",
                                      pick_window=lambda: calls.append(1))
        self.assertEqual(calls, [])
        self.assertEqual(len(self.started), 1)

    def test_no_reopen_after_ctrl_c(self):
        settings.PICKED_IN_WINDOW = True

        def interrupted(cmd, **kw):
            raise KeyboardInterrupt
        calls = []
        with mock.patch.object(cli, "run_scrcpy_supervised", interrupted):
            rc = cli._plain_scrcpy_with_window(_args(), "192.168.0.10", 5555, False, True, "auto",
                                               pick_window=lambda: calls.append(1))
        self.assertEqual((rc, calls), (0, []))

    def test_window_unavailable_finishes(self):
        settings.PICKED_IN_WINDOW = True
        rc = cli._plain_scrcpy_with_window(_args(), "192.168.0.10", 5555, False, True, "auto",
                                           pick_window=lambda: None)
        self.assertEqual((rc, len(self.started)), (0, 1))

    def test_quality_from_window_applies_to_next_session(self):
        settings.PICKED_IN_WINDOW = True
        args = _args()

        def pick():
            if len(self.started) == 1:
                settings.UI_QUALITY = "low"
                return ("192.168.0.50", 5555, True)
            return None
        cli._plain_scrcpy_with_window(args, "192.168.0.10", 5555, False, True, "auto",
                                      pick_window=pick)
        self.assertEqual(args.quality, "low")


if __name__ == "__main__":
    unittest.main()
