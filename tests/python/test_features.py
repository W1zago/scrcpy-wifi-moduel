"""Тести нової логіки: історія пристроїв, якість з вікна, автоперепідключення scrcpy,
пояснення помилок, сесія вікна. Без мережі й телефону.

Запуск з кореня репо:  python -m unittest discover -s tests/python -v
"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import adb, history, quality, scrcpy, ui_backend  # noqa: E402


class _TempHistory(unittest.TestCase):
    """Історія пишеться в тимчасову теку, а не в build/ репозиторію."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(history, "STATE_DIR", d),
            mock.patch.object(history, "HISTORY_FILE", d / "devices.json"),
            mock.patch.object(history, "LEGACY_FILE", d / "last_phone.txt"),
        ]
        for p in self._patches:
            p.start()
        self.dir = d

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()


class HistoryTest(_TempHistory):
    def test_empty(self):
        self.assertEqual(history.list_recent(), [])
        self.assertEqual(history.load_last_phone(), "")

    def test_record_orders_newest_first_and_counts(self):
        with mock.patch.object(history.time, "time", side_effect=[100, 200, 300]):
            history.record_connection("192.168.1.10", 41000, "Pixel")
            history.record_connection("192.168.1.11", 42000, "Galaxy")
            history.record_connection("192.168.1.10", 43000)  # той самий IP, новий порт
        items = history.list_recent()
        self.assertEqual([d["ip"] for d in items], ["192.168.1.10", "192.168.1.11"])
        self.assertEqual(items[0]["port"], 43000)
        self.assertEqual(items[0]["name"], "Pixel")  # ім'я не губиться без нового
        self.assertEqual(items[0]["count"], 2)
        self.assertEqual(history.load_last_phone(), "192.168.1.10:43000")

    def test_limit(self):
        for i in range(history.MAX_ENTRIES + 5):
            history.record_connection(f"10.0.0.{i}", 5555)
        self.assertEqual(len(history.list_recent()), history.MAX_ENTRIES)

    def test_forget(self):
        history.record_connection("10.0.0.1", 5555)
        self.assertTrue(history.forget("10.0.0.1"))
        self.assertFalse(history.forget("10.0.0.1"))
        self.assertEqual(history.list_recent(), [])

    def test_bad_input_ignored(self):
        history.record_connection("", 5555)
        history.record_connection("10.0.0.1", "abc")
        history.save_last_phone("10.0.0.2")  # без порту
        self.assertEqual(history.list_recent(), [])

    def test_migrates_legacy_file(self):
        (self.dir / "last_phone.txt").write_text("192.168.0.5:37123\n", encoding="utf-8")
        self.assertEqual(history.load_last_phone(), "192.168.0.5:37123")
        self.assertEqual(history.known_ports("192.168.0.5"), [37123])

    def test_corrupt_file_does_not_crash(self):
        (self.dir / "devices.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(history.list_recent(), [])
        history.record_connection("10.0.0.1", 5555)
        data = json.loads((self.dir / "devices.json").read_text(encoding="utf-8"))
        self.assertEqual(data["devices"][0]["ip"], "10.0.0.1")


class QualityArgsTest(unittest.TestCase):
    def test_fixed_presets(self):
        self.assertEqual(quality.quality_args_for("high"), ([], "high"))
        args, prof = quality.quality_args_for("low")
        self.assertEqual(prof, "low")
        self.assertIn("-m", args)
        self.assertEqual(quality.quality_args_for("bogus")[1], "high")  # невідоме -> auto без IP

    def test_auto_uses_measurement(self):
        bad = lambda ip: {"ok": True, "rtt_avg": 150.0, "loss": 10.0}  # noqa: E731
        args, prof = quality.quality_args_for("auto", "10.0.0.1", measure=bad)
        self.assertEqual(prof, "low")
        self.assertTrue(args)
        none = lambda ip: {"ok": False}  # noqa: E731
        self.assertEqual(quality.quality_args_for("auto", "10.0.0.1", measure=none), ([], "high"))


class _FakeProc:
    def __init__(self, rc):
        self.returncode = rc


class SupervisorTest(unittest.TestCase):
    def _run(self, codes, wait_result=None, **kw):
        started = []

        def popen(cmd):
            started.append(list(cmd))
            return _FakeProc(codes[len(started) - 1])

        events = []
        with mock.patch.object(scrcpy, "wait_for_device",
                               side_effect=lambda ip, port, **_: wait_result(port)
                               if wait_result else port), \
                mock.patch.object(scrcpy, "record_connection"), \
                mock.patch.object(scrcpy, "log"), mock.patch.object(scrcpy, "log_cmd"):
            rc = scrcpy.run_scrcpy_supervised(
                ["scrcpy", "-s", "10.0.0.1:5555"], ip="10.0.0.1", port=5555,
                on_event=lambda k, i: events.append(k), popen=popen,
                waiter=lambda p: p.returncode, **kw)
        return rc, started, events

    def test_user_closed_window_no_restart(self):
        rc, started, events = self._run([0])
        self.assertEqual((rc, len(started), events), (0, 1, []))

    def test_startup_error_no_restart(self):
        rc, started, _ = self._run([1])
        self.assertEqual((rc, len(started)), (1, 1))

    def test_quick_error_after_reconnect_is_another_attempt(self):
        rc, started, events = self._run([2, 1, 0])
        self.assertEqual((rc, len(started)), (0, 3))
        self.assertEqual(self._run([2, 1, 1, 1], max_restarts=2)[0], 1)

    def test_disconnect_then_reconnect(self):
        rc, started, events = self._run([2, 0])
        self.assertEqual(rc, 0)
        self.assertEqual(len(started), 2)
        self.assertEqual(events, ["reconnecting", "reconnected"])

    def test_new_port_updates_serial(self):
        rc, started, _ = self._run([2, 0], wait_result=lambda port: 40001)
        self.assertEqual(started[1], ["scrcpy", "-s", "10.0.0.1:40001"])

    def test_gives_up_after_max_restarts(self):
        rc, started, events = self._run([2, 2, 2, 2], max_restarts=2)
        self.assertEqual(rc, 2)
        self.assertEqual(len(started), 3)
        self.assertEqual(events[-1], "lost")

    def test_phone_never_returns(self):
        rc, started, events = self._run([2], wait_result=lambda port: 0)
        self.assertEqual((rc, len(started)), (2, 1))
        self.assertEqual(events, ["reconnecting", "lost"])


class WaitForDeviceTest(unittest.TestCase):
    def test_finds_new_port_via_mdns(self):
        tries = []

        def connect(ip, port):
            tries.append(port)
            return port == 40002

        disc = lambda: [{"kind": "connect", "ips": ["10.0.0.1"], "port": 40002}]  # noqa: E731
        with mock.patch.object(scrcpy.time, "sleep"), mock.patch.object(scrcpy, "log"):
            port = scrcpy.wait_for_device("10.0.0.1", 5555, timeout=30,
                                          connect=connect, discover=disc)
        self.assertEqual(port, 40002)
        self.assertEqual(tries[:3], [5555, 5555, 5555])

    def test_stop_event(self):
        stop = types.SimpleNamespace(is_set=lambda: True, wait=lambda t: True)
        self.assertEqual(scrcpy.wait_for_device("10.0.0.1", 5555, stop_event=stop,
                                                connect=lambda i, p: True), 0)


class ExplainTest(unittest.TestCase):
    def test_pair_failures(self):
        self.assertIn("Wrong pairing code", adb.explain_pair_failure("Failed: Wrong password or connection was dropped"))
        self.assertIn("timed out", adb.explain_pair_failure("timeout"))
        self.assertIn("port is closed", adb.explain_pair_failure("failed to connect to 1.2.3.4:5: refused"))
        self.assertIn("no answer", adb.explain_pair_failure(""))

    def test_connect_other_subnet(self):
        import ipaddress
        with mock.patch.object(adb, "get_local_subnets",
                               return_value=[ipaddress.ip_network("192.168.1.0/24")]):
            self.assertIn("not on this PC's network", adb.explain_connect_failure("10.9.9.9", 5555))

    def test_connect_unauthorized(self):
        import ipaddress
        with mock.patch.object(adb, "get_local_subnets",
                               return_value=[ipaddress.ip_network("192.168.1.0/24")]), \
                mock.patch.object(adb, "adb_devices",
                                  return_value=[("192.168.1.5:5555", "unauthorized", "")]):
            self.assertIn("allow", adb.explain_connect_failure("192.168.1.5", 5555))

    def test_connect_closed_port(self):
        with mock.patch.object(adb, "get_local_subnets", return_value=[]), \
                mock.patch.object(adb, "adb_devices", return_value=[]), \
                mock.patch.object(adb, "_tcp_port_open", return_value=False), \
                mock.patch.object(adb, "_host_answers_ping", return_value=True):
            self.assertIn("is closed", adb.explain_connect_failure("192.168.1.5", 41000))

    def test_bad_ip(self):
        self.assertIn("not a valid IP", adb.explain_connect_failure("phone", 5555))


class UiSessionTest(_TempHistory):
    def _session(self):
        self.events = []
        return ui_backend.UiSession(lambda e, d: self.events.append((e, d)))

    def test_report_device_dedupes_and_prefers_connect(self):
        s = self._session()
        s.report_device({"kind": "connect", "ip": "10.0.0.1", "port": 40000, "name": "Pixel"})
        s.report_device({"kind": "connect", "ip": "10.0.0.1", "port": 40000, "name": "Pixel"})
        s.report_device({"kind": "lan", "ip": "10.0.0.1", "port": 5555, "name": "Pixel"})
        found = [d for e, d in self.events if e == "device-found"]
        self.assertEqual(len(found), 1)

    def test_tailscale_phones_are_listed(self):
        peers = [{"os": "android", "ip": "100.101.1.2", "name": "a34", "online": True},
                 {"os": "android", "ip": "100.101.1.3", "name": "rebooted", "online": True},
                 {"os": "android", "ip": "100.101.1.4", "name": "off", "online": False},
                 {"os": "linux", "ip": "100.101.1.5", "name": "laptop", "online": True}]
        s = self._session()
        with mock.patch.object(ui_backend.tailscale, "status", lambda: {"peers": peers}), \
                mock.patch.object(ui_backend, "_tcp_port_open",
                                  lambda ip, port, t: ip == "100.101.1.2"):
            s._scan_tailscale()
        found = [(d["kind"], d["ip"], d["port"], d["state"]) for e, d in self.events
                 if e == "device-found"]
        self.assertEqual(found, [("tailscale", "100.101.1.2", 5555, "device"),
                                 ("tailscale", "100.101.1.3", 5555, "no_adb")])

    def test_recent_tailscale_phone_is_not_duplicated(self):
        history.record_connection("100.101.1.2", 5555, "a34")
        peers = [{"os": "android", "ip": "100.101.1.2", "name": "a34", "online": True}]
        s = self._session()
        with mock.patch.object(ui_backend.tailscale, "status", lambda: {"peers": peers}), \
                mock.patch.object(ui_backend, "_tcp_port_open", lambda *a: True):
            s._report_recent()
            s._scan_tailscale()
        self.assertEqual([e for e, _d in self.events], ["device-found"])

    def test_scan_without_tailscale_is_silent(self):
        s = self._session()
        with mock.patch.object(ui_backend.tailscale, "status", lambda: None):
            s._scan_tailscale()
        self.assertEqual(self.events, [])

    def test_tailscale_connect_does_not_sweep_ports(self):
        s = self._session()
        with mock.patch.object(ui_backend, "adb_connect_fast", lambda *a, **k: False), \
                mock.patch.object(ui_backend, "explain_connect_failure", lambda ip, port: "why"), \
                mock.patch.object(ui_backend, "_find_connect_port_after_pair") as sweep:
            s.connect("100.101.1.2", 5555)
        sweep.assert_not_called()
        self.assertEqual(self.events[-1][1]["error"], "why")

    def test_tailscale_errors_and_quality(self):
        with mock.patch.object(adb, "adb_devices", lambda: []), \
                mock.patch.object(adb, "_tcp_port_open", lambda *a: False):
            self.assertIn("remote-pair", adb.explain_connect_failure("100.101.1.2", 5555))
        fast = {"ok": True, "rtt_avg": 5, "loss": 0}
        self.assertEqual(quality.quality_args_for("auto", "100.101.1.2", lambda ip: fast)[1], "medium")
        self.assertEqual(quality.quality_args_for("auto", "192.168.0.5", lambda ip: fast)[1], "high")

    def test_port_candidates_order(self):
        history.record_connection("10.0.0.1", 37000)
        s = self._session()
        s.mdns_connect["10.0.0.1"] = 41000
        self.assertEqual(s._port_candidates("10.0.0.1", 5555), [5555, 41000, 37000])
        self.assertEqual(s._port_candidates("10.0.0.1", 0), [41000, 37000])

    def test_forget_and_history_commands(self):
        history.record_connection("10.0.0.1", 5555, "Pixel")
        s = self._session()
        s.handle({"type": "history"})
        self.assertEqual(self.events[-1][0], "history")
        self.assertEqual(self.events[-1][1][0]["name"], "Pixel")
        s.handle({"type": "forget", "ip": "10.0.0.1"})
        self.assertEqual(self.events[-1], ("history", []))
        self.assertEqual(s.handle({"type": "close"}), "close")

    def test_connect_success_records_and_launches(self):
        launched = []
        s = self._session()
        s.on_connected = lambda ip, port, name, q: launched.append((ip, port, q)) or True
        with mock.patch.object(ui_backend, "adb_connect_fast", return_value=True), \
                mock.patch.object(ui_backend, "get_device_display_name", return_value="Pixel 8"):
            s.connect("10.0.0.1", 41000, "medium")
        self.assertEqual(launched, [("10.0.0.1", 41000, "medium")])
        result = [d for e, d in self.events if e == "connect-result"][0]
        self.assertTrue(result["success"])
        self.assertTrue(result["scrcpy"])
        self.assertEqual(history.list_recent()[0]["name"], "Pixel 8")

    def test_connect_failure_explains(self):
        s = self._session()
        with mock.patch.object(ui_backend, "adb_connect_fast", return_value=False), \
                mock.patch.object(ui_backend, "_find_connect_port_after_pair", return_value=0), \
                mock.patch.object(ui_backend, "explain_connect_failure", return_value="WHY"):
            s.connect("10.0.0.1", 41000)
        result = [d for e, d in self.events if e == "connect-result"][0]
        self.assertEqual((result["success"], result["error"]), (False, "WHY"))

    def test_pair_failure_explains(self):
        s = self._session()
        with mock.patch.object(ui_backend, "adb_pair_verify", return_value=False), \
                mock.patch.object(ui_backend, "explain_pair_failure", return_value="CODE"):
            s.pair("10.0.0.1", 37000, "123456")
        result = [d for e, d in self.events if e == "pair-result"][0]
        self.assertEqual(result["error"], "CODE")


if __name__ == "__main__":
    unittest.main()
