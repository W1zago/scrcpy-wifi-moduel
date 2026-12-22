"""Автопідключення (вікно закрили без вибору): телефон в іншій мережі -> через Tailscale."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import console, remote  # noqa: E402

TS_IP = "100.101.1.2"
USB = [("SERIAL", "device", "usb")]


def _peer(ip, name="a34"):
    return {"os": "android", "ip": ip, "name": name, "online": True}


class ConsoleTailscaleTest(unittest.TestCase):
    def setUp(self):
        self.peers = [_peer(TS_IP)]
        self.open_ips = {TS_IP}
        self.verified = []
        self.saved = []
        repl = {
            "run": lambda *a, **k: None,
            "print_adb_devices": lambda: [],
            "detect_phone_ips": lambda serial: ["192.168.0.126"],
            "load_last_phone": lambda: "",
            "save_last_phone": self.saved.append,
            "_tcp_port_open": lambda ip, port, t: ip in self.open_ips,
            "adb_connect_fast": lambda ip, port, timeout=5.0: True,
            "adb_connect_verify": lambda ip, port: self.verified.append(ip) or ip in self.open_ips,
        }
        for name, fn in repl.items():
            self._patch(console, name, fn)
        self._patch(console.time, "sleep", lambda s: None)
        self._patch(console.tailscale, "status", lambda: {"peers": self.peers})
        self._patch(remote, "_ts_known", lambda: [])

    def _patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def _setup(self, devs):
        return console.setup_phone_wifi(5555, "", False, devs, use_gui=False,
                                        allow_wireless=False, allow_scan=False)

    def test_usb_phone_on_another_network(self):
        self.assertEqual(self._setup(USB), (TS_IP, 5555, False))
        self.assertEqual(self.verified, [])            # без спроб на недосяжну Wi-Fi адресу
        self.assertEqual(self.saved, [f"{TS_IP}:5555"])

    def test_usb_phone_on_same_wifi_stays_on_wifi(self):
        self.open_ips.add("192.168.0.126")
        self.assertEqual(self._setup(USB), ("192.168.0.126", 5555, False))

    def test_no_cable(self):
        self.assertEqual(self._setup([]), (TS_IP, 5555, False))

    def test_unknown_several_phones_or_closed_port_are_not_used(self):
        self.peers.append(_peer("100.101.1.3", "other"))
        self.assertTrue(self._setup([])[2])
        self.peers.pop()
        self.open_ips.clear()
        self.assertTrue(self._setup([])[2])


if __name__ == "__main__":
    unittest.main()
